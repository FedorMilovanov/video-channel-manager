"""Series 04 owner-authorized publish-first QUIZ rollout and hold boundary tests."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
import yaml

from video_channel_manager import lordchrist_quiz as quiz
from video_channel_manager.telegram_channel_profile import load_channel_profile
from video_channel_manager.telegram_editorial_hold import (
    EditorialExecutionHold,
    require_execution_not_held,
    require_quiz_target_not_held,
)
from video_channel_manager.telegram_multichannel_release import load_release
from video_channel_manager.telegram_multichannel_state import (
    initialize_ledger,
    mark_published,
    prepare_next,
)
from video_channel_manager.telegram_multichannel_transport import (
    GenericSendReceipt,
    GenericTargetProof,
    send_poll_once,
)
from video_channel_manager.telegram_publication_freshness import (
    next_publication_freshness,
    publication_freshness,
    scheduled_writer_admission,
)
from video_channel_manager.telegram_target_binding import load_target_binding

ROOT = Path(__file__).resolve().parents[1]
SERIES_04 = "lordchrist-quiz-series-04"
SERIES_03 = "lordchrist-quiz-series-03"
WORKFLOW_04 = ROOT / ".github/workflows/lordchrist-quiz-series-04-poster.yml"
RETIRED_03 = ROOT / ".github/retired-workflows/lordchrist-quiz-series-03-poster.yml"

EXPECTED_S04_SLUGS = (
    "melchizedek-greater",
    "ark-right-order",
    "bronze-serpent",
    "isaac-return",
    "david-bread",
    "one-sacrifice",
    "faith-and-works",
    "adam-christ",
)


def _target(profile, binding, now: datetime) -> GenericTargetProof:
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
        chat_title=profile.channel_title,
        chat_type="channel",
        member_status="administrator",
        can_post_messages=True,
        checked_at_utc=now,
    )


def test_series04_spec_editorial_quality_and_balanced_answer_keys() -> None:
    series = quiz.load_quiz_series(quiz.series_spec_path(SERIES_04))
    assert series.series_id == SERIES_04
    assert len(series.items) == 8
    assert [item.publication_id for item in series.items] == [
        f"lordchrist-quiz-s04-{slug}" for slug in EXPECTED_S04_SLUGS
    ]
    assert series.items[0].scheduled_at.isoformat() == "2026-12-01T13:00:00+03:00"
    assert series.items[-1].scheduled_at.isoformat() == "2026-12-15T13:00:00+03:00"
    assert all(
        nxt.scheduled_at - cur.scheduled_at == timedelta(days=2)
        for cur, nxt in zip(series.items, series.items[1:], strict=False)
    )

    key_counts = [0, 0, 0, 0]
    for item in series.items:
        assert item.layout == "v2"
        assert quiz.build_poll_description(item) is None
        assert len(item.options) == 4
        assert len({opt.casefold() for opt in item.options}) == 4
        assert 45 <= len(item.question) <= 300
        assert 100 <= len(item.explanation) <= 200
        assert "\n\n" in item.explanation
        assert any(ref in item.explanation for ref in item.scripture_references)
        key_counts[item.correct_option_index] += 1

    # Exact 2-2-2-2 positional balance across the 8 quizzes.
    assert key_counts == [2, 2, 2, 2]

    # Verify the 4 weak/self-negating distractors were replaced.
    joined_options = " | ".join(opt for item in series.items for opt in item.options)
    assert "не свидетельствуют о превосходстве" not in joined_options
    assert "но без шестов" not in joined_options
    assert "отменит обещание о потомстве" not in joined_options
    assert "Дела могут заменить веру" not in joined_options


def test_series04_runtime_and_signoff_pass_execution_gate_while_series03_v2_is_authorized() -> None:
    validated = quiz.validate_series(
        SERIES_04,
        require_release_authorized=True,
        require_execution_authorized=True,
    )
    assert validated["release_id"] == "lordchrist-quiz-series-04-v1"
    assert validated["release_authorized"] is True
    assert validated["items"] == 8

    # Owner directive 2026-12-26 lifted the Series 03 editorial HOLD: the sealed
    # v1 history stays valid and execution proceeds through the digest-pinned
    # v2 successor that re-dates the eight still-pending slots.
    assert quiz.validate_series(SERIES_03, require_execution_authorized=True)["release_authorized"] is True
    successor = quiz.validate_series(SERIES_03, require_execution_authorized=True, release_version=2)
    assert successor["release_id"] == "lordchrist-quiz-series-03-v2"
    assert successor["release_authorized"] is True


def test_series04_can_initialize_prepare_and_dispatch_only_exact_authorized_payloads(
    tmp_path: Path,
) -> None:
    profile = load_channel_profile(quiz.PROFILE_PATH)
    binding = load_target_binding(quiz.BINDING_PATH, profile)
    release = load_release(quiz.series_runtime_path(SERIES_04))

    ledger_path = quiz.series_state_init(SERIES_04, tmp_path)
    assert quiz.series_state_check(SERIES_04, tmp_path) == {"pending": 8}

    # Build a synthetic verified historical canary ledger from the archived city-of-palms release.
    canary_release = load_release(quiz.runtime_path("lordchrist-quiz-city-of-palms"))
    canary_ledger = initialize_ledger(release).model_copy(
        update={
            "release_digest": canary_release.digest,
            "release_id": canary_release.release_id,
            "entries": {
                "lordchrist-quiz-city-of-palms": initialize_ledger(release)
                .entries["lordchrist-quiz-s04-melchizedek-greater"]
                .model_copy(
                    update={
                        "publication_id": "lordchrist-quiz-city-of-palms",
                        "provider_payload_sha256": canary_release.items[0].payload.provider_payload_sha256,
                        "state": "published",
                        "provider_effect": "verified",
                        "intent_id": "a" * 32,
                        "dispatch_mode": "manual",
                        "workflow_run_id": "1",
                        "workflow_run_attempt": "1",
                        "github_sha": "1" * 40,
                        "github_workflow_sha": "2" * 40,
                        "attempted_at_utc": datetime(2026, 10, 29, 17, 23, tzinfo=UTC),
                        "published_at_utc": datetime(2026, 10, 29, 17, 23, tzinfo=UTC),
                        "message_id": 1591,
                        "message_url": "https://t.me/lordchrist/1591",
                        "actual_chat_id": binding.chat_id,
                        "actual_chat_username": binding.chat_username,
                        "bot_id": binding.bot_id,
                        "bot_username": binding.bot_username,
                    }
                )
            },
        }
    )

    due_utc = datetime(2026, 12, 1, 10, 17, tzinfo=UTC)  # 13:17 MSK on 2026-12-01
    decision = publication_freshness(
        release,
        "lordchrist-quiz-s04-melchizedek-greater",
        now=due_utc,
        max_lag_minutes=360,
    )
    assert decision.eligible is True

    ledger = quiz.load_ledger(ledger_path, release)
    target = _target(profile, binding, due_utc)
    prepared = prepare_next(
        profile,
        release,
        ledger,
        run_id="999",
        run_attempt="1",
        github_sha="1" * 40,
        github_workflow_sha="2" * 40,
        mode="scheduled",
        target=target,
        verified_canary=(canary_release, canary_ledger),
        now=due_utc,
    )
    assert prepared.envelope is not None
    assert prepared.envelope.publication_id == "lordchrist-quiz-s04-melchizedek-greater"

    # A real durable intent remains blocked, even long after its slot.
    original = ledger.model_dump_json()
    required, admission = scheduled_writer_admission(
        release, ledger, now=due_utc + timedelta(days=1), max_lag_minutes=360
    )
    assert required
    assert "strict queue blocked" in admission.reason
    assert ledger.model_dump_json() == original

    first_payload = release.items[0].payload

    def fake_telegram(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "ok": True,
                "result": {
                    "message_id": 2001,
                    "chat": {
                        "id": binding.chat_id,
                        "type": "channel",
                        "username": binding.chat_username,
                        "title": profile.channel_title,
                    },
                    "poll": {
                        "id": "poll-2001",
                        "question": first_payload.question,
                        "options": [{"text": opt, "voter_count": 0} for opt in first_payload.options],
                        "type": "quiz",
                        "is_anonymous": True,
                        "allows_multiple_answers": False,
                        "allows_revoting": False,
                        "members_only": False,
                        "correct_option_ids": list(first_payload.correct_option_ids or ()),
                        "explanation": first_payload.explanation,
                    },
                },
            },
            request=request,
        )

    with httpx.Client(transport=httpx.MockTransport(fake_telegram)) as client:
        receipt = send_poll_once(
            profile,
            target,
            first_payload,
            token="synthetic-token",
            client=client,
            now=due_utc,
        )
    assert isinstance(receipt, GenericSendReceipt)
    mark_published(ledger, prepared.envelope, receipt)
    assert ledger.entries["lordchrist-quiz-s04-melchizedek-greater"].state == "published"
    original = ledger.model_dump_json()
    required, admission = scheduled_writer_admission(release, ledger, now=due_utc, max_lag_minutes=360)
    assert not required
    assert admission.reason == "publication_not_due"
    assert ledger.model_dump_json() == original

    # Mutating a single word of an authorized Series 04 payload immediately trips the hold!
    tampered_payload = first_payload.model_copy(update={"question": first_payload.question + "?"})
    with pytest.raises(EditorialExecutionHold, match="QUIZ requires"):
        require_quiz_target_not_held(
            channel_username="@lordchrist",
            chat_id=binding.chat_id,
            poll_type="quiz",
            payload=tampered_payload,
        )

    tampered_release = release.model_copy(update={"reviewed_by": "Tampered"})
    with pytest.raises(EditorialExecutionHold, match="QUIZ requires"):
        require_execution_not_held(tampered_release)

    # Channel/chat mismatch and missing signoff also fail closed.
    with pytest.raises(EditorialExecutionHold, match="QUIZ requires"):
        require_quiz_target_not_held(
            channel_username="@otherchannel",
            chat_id=binding.chat_id,
            poll_type="quiz",
            payload=first_payload,
        )
    with pytest.raises(EditorialExecutionHold, match="QUIZ requires"):
        require_quiz_target_not_held(
            channel_username="@lordchrist",
            chat_id=-1001234567890,
            poll_type="quiz",
            payload=first_payload,
        )


def test_editorial_hold_fails_closed_when_signoff_is_missing_or_invalid(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    profile = load_channel_profile(quiz.PROFILE_PATH)
    binding = load_target_binding(quiz.BINDING_PATH, profile)
    release = load_release(quiz.series_runtime_path(SERIES_04))
    series = quiz.load_quiz_series(quiz.series_spec_path(SERIES_04))
    first_payload = release.items[0].payload

    monkeypatch.setattr(quiz, "QUIZ_DIR", tmp_path)
    # Copy spec & runtime without signoff -> validate_series raises ValueError -> hold fails closed.
    (tmp_path / f"{SERIES_04}.json").write_bytes(
        (ROOT / f"content/telegram/lordchrist/quiz/{SERIES_04}.json").read_bytes()
    )
    (tmp_path / f"{SERIES_04}-runtime.json").write_bytes(
        (ROOT / f"content/telegram/lordchrist/quiz/{SERIES_04}-runtime.json").read_bytes()
    )
    with pytest.raises(EditorialExecutionHold, match="QUIZ requires"):
        require_execution_not_held(release)
    with pytest.raises(EditorialExecutionHold, match="QUIZ requires"):
        require_quiz_target_not_held(
            channel_username=profile.channel_username,
            chat_id=binding.chat_id,
            poll_type="quiz",
            payload=first_payload,
        )

    # Invalid owner publish-first signoff fields are rejected.
    bad_signoff = {
        "series_id": SERIES_04,
        "approval_state": "owner_publish_first_post_publication_human_review",
        "independent_human_pre_publication_review_claimed": True,
        "items": [{} for _ in series.items],
    }
    signoff_path = tmp_path / f"{SERIES_04}-editorial-signoff.json"
    signoff_path.write_text(__import__("json").dumps(bad_signoff), encoding="utf-8")
    with pytest.raises(ValueError, match="missing exact policy and series authorization provenance"):
        quiz.require_future_series_editorial_signoff(series)

    bad_item_signoff = {
        "series_id": SERIES_04,
        "approval_state": "owner_publish_first_post_publication_human_review",
        "independent_human_pre_publication_review_claimed": False,
        "owner_policy_decision_url": quiz.OWNER_PUBLISH_FIRST_POLICY_URL,
        "owner_policy_pr_number": quiz.OWNER_PUBLISH_FIRST_PR_NUMBER,
        "owner_policy_comment_id": quiz.OWNER_PUBLISH_FIRST_COMMENT_ID,
        "owner_policy_merged_commit_sha": quiz.OWNER_PUBLISH_FIRST_MERGED_COMMIT_SHA,
        "owner_series_decision_url": quiz.OWNER_SERIES04_DECISION_URL,
        "owner_series_decision_pr_number": quiz.OWNER_SERIES04_DECISION_PR_NUMBER,
        "owner_series_decision_merged_commit_sha": quiz.OWNER_SERIES04_DECISION_MERGED_COMMIT_SHA,
        "owner_series_authorization": quiz.OWNER_SERIES04_AUTHORIZATION,
        "items": [{"publication_id": item.publication_id} for item in series.items],
    }
    signoff_path.write_text(__import__("json").dumps(bad_item_signoff), encoding="utf-8")
    with pytest.raises(ValueError, match="missing exact owner publish-first evidence"):
        quiz.require_future_series_editorial_signoff(series)

    bad_item_signoff["items"][0] = None  # type: ignore[index]
    signoff_path.write_text(__import__("json").dumps(bad_item_signoff), encoding="utf-8")
    with pytest.raises(ValueError, match="item review must be an object"):
        quiz.require_future_series_editorial_signoff(series)


def test_owner_publish_first_binds_exact_owner_decision_per_series(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    series = quiz.load_quiz_series(quiz.series_spec_path(SERIES_04))
    signoff = json.loads(
        (ROOT / f"content/telegram/lordchrist/quiz/{SERIES_04}-editorial-signoff.json").read_text(encoding="utf-8")
    )
    monkeypatch.setattr(quiz, "QUIZ_DIR", tmp_path)

    series04_path = tmp_path / f"{SERIES_04}-editorial-signoff.json"
    series04_path.write_text(json.dumps(signoff, ensure_ascii=False), encoding="utf-8")
    # The existing exact owner-authorized Series 04 release remains valid.
    quiz.require_future_series_editorial_signoff(series)

    # No series may reuse another series' authorization: copying the
    # complete Series 04 signoff fails the exact provenance check for
    # Series 05 and for Series 06 (whose own branch pins decision PR #1419).
    series05_id = "lordchrist-quiz-series-05"
    series05 = series.model_copy(update={"series_id": series05_id})
    copied_signoff = {**signoff, "series_id": series05_id}
    (tmp_path / f"{series05_id}-editorial-signoff.json").write_text(
        json.dumps(copied_signoff, ensure_ascii=False), encoding="utf-8"
    )
    with pytest.raises(ValueError, match="missing exact policy and series authorization provenance"):
        quiz.require_future_series_editorial_signoff(series05)

    series06_id = "lordchrist-quiz-series-06"
    series06 = series.model_copy(update={"series_id": series06_id})
    copied_s06_signoff = {**signoff, "series_id": series06_id}
    (tmp_path / f"{series06_id}-editorial-signoff.json").write_text(
        json.dumps(copied_s06_signoff, ensure_ascii=False), encoding="utf-8"
    )
    with pytest.raises(ValueError, match="missing exact policy and series authorization provenance"):
        quiz.require_future_series_editorial_signoff(series06)

    # Series 04 itself must carry the separate owner decision, not just #1148.
    missing_series_decision = dict(signoff)
    missing_series_decision.pop("owner_series_decision_url")
    missing_series_decision.pop("owner_series_decision_pr_number")
    missing_series_decision.pop("owner_series_decision_merged_commit_sha")
    series04_path.write_text(json.dumps(missing_series_decision, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(ValueError, match="missing exact policy and series authorization provenance"):
        quiz.require_future_series_editorial_signoff(series)

    # The per-item source digest remains mandatory under the exact owner decision.
    tampered_digest = json.loads(json.dumps(signoff))
    tampered_digest["items"][0]["source_sha256"] = "sha256:" + "0" * 64
    series04_path.write_text(json.dumps(tampered_digest, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(ValueError, match="missing exact owner publish-first evidence"):
        quiz.require_future_series_editorial_signoff(series)

    # Updating both the spec and its local signoff digest still cannot extend
    # the exact item authorization recorded in the owner-merged PR #1164.
    changed_first = series.items[0].model_copy(update={"question": series.items[0].question + "!"})
    changed_series = series.model_copy(update={"items": (changed_first, *series.items[1:])})
    changed_item_signoff = json.loads(json.dumps(signoff))
    changed_item_signoff["items"][0]["source_sha256"] = quiz.spec_source_sha256(changed_first)
    assert changed_item_signoff["items"][0]["source_sha256"] != signoff["items"][0]["source_sha256"]
    series04_path.write_text(json.dumps(changed_item_signoff, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(ValueError, match="exact Series 04 item set authorized by PR #1164"):
        quiz.require_future_series_editorial_signoff(changed_series)

    # Retired Series 01 keeps its historical no-retroactive-signoff behavior.
    retired_series01 = series.model_copy(update={"series_id": "lordchrist-quiz-series-01"})
    quiz.require_future_series_editorial_signoff(retired_series01)


def test_series04_schedule_retired_and_manual_recovery_preserved() -> None:
    assert WORKFLOW_04.is_file()
    assert RETIRED_03.is_file()
    wf = WORKFLOW_04.read_text(encoding="utf-8")
    assert "SERIES_ID: lordchrist-quiz-series-04" in wf
    assert "github.ref == 'refs/heads/main'" in wf
    assert "github.event_name != 'schedule'" not in wf
    assert "Series 03 publication on editorial hold" not in wf
    assert "  schedule:" in wf
    assert 'cron: "5 12 * * *"' in wf
    assert "active-series.json" in wf
    assert "workflow_dispatch:" in wf
    assert "- reconcile-outcome" in wf
    assert "::warning title=lordchrist-quiz-series-04::" in wf


@pytest.mark.parametrize(
    ("offset_minutes", "expected_writer", "expected_reason"),
    [
        (-60, False, "publication_not_due"),
        (-6, False, "publication_not_due"),
        (-5, True, "publication_not_due"),
        (0, True, "publication_fresh"),
        (359, True, "publication_fresh"),
        (360, True, "publication_too_stale"),
    ],
)
def test_series04_read_only_admission_never_changes_ledger(
    offset_minutes: int, expected_writer: bool, expected_reason: str
) -> None:
    release = load_release(quiz.series_runtime_path(SERIES_04))
    ledger = initialize_ledger(release)
    first = release.items[0]
    now = first.scheduled_at + timedelta(minutes=offset_minutes)
    original = ledger.model_dump_json()
    required, decision = scheduled_writer_admission(release, ledger, now=now, max_lag_minutes=360)
    assert required is expected_writer
    assert decision.reason == expected_reason
    assert ledger.model_dump_json() == original


def test_series04_admission_handles_terminal_and_blocked_states_without_mutation() -> None:
    release = load_release(quiz.series_runtime_path(SERIES_04))
    ledger = initialize_ledger(release)
    now = release.items[-1].scheduled_at + timedelta(days=1)
    first = ledger.entries[release.items[0].publication_id]
    first.state = "failed"
    first.provider_effect = "not_dispatched"
    original = ledger.model_dump_json()
    required, decision = scheduled_writer_admission(release, ledger, now=now, max_lag_minutes=360)
    assert required
    assert "strict queue blocked" in decision.reason
    assert ledger.model_dump_json() == original

    for entry in ledger.entries.values():
        entry.state = "skipped"
        entry.provider_effect = "impossible"
    original = ledger.model_dump_json()
    required, decision = scheduled_writer_admission(release, ledger, now=now, max_lag_minutes=360)
    assert not required
    assert decision.reason == "release complete"
    assert ledger.model_dump_json() == original


def test_series04_admission_rejects_bad_inputs() -> None:
    release = load_release(quiz.series_runtime_path(SERIES_04))
    ledger = initialize_ledger(release)
    now = release.items[0].scheduled_at
    with pytest.raises(ValueError, match="timezone-aware"):
        scheduled_writer_admission(release, ledger, now=now.replace(tzinfo=None))
    with pytest.raises(ValueError, match="between 1 and 360"):
        scheduled_writer_admission(release, ledger, now=now, max_lag_minutes=361)
    with pytest.raises(ValueError, match="authorized immutable release"):
        scheduled_writer_admission(release.model_copy(update={"release_authorized": False}), ledger, now=now)
    ledger.release_digest = "sha256:" + "0" * 64
    with pytest.raises(ValueError, match="ledger identity differs"):
        scheduled_writer_admission(release, ledger, now=now)


def test_series04_admission_cli_is_read_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from video_channel_manager import telegram_publication_freshness as freshness

    release_path = quiz.series_runtime_path(SERIES_04)
    release = load_release(release_path)
    ledger = initialize_ledger(release)
    for entry in ledger.entries.values():
        entry.state = "skipped"
    path = tmp_path / "ledger.json"
    path.write_text(ledger.model_dump_json(), encoding="utf-8")
    original = path.read_bytes()
    monkeypatch.setattr(
        "sys.argv",
        [
            "freshness",
            "admission",
            "--release",
            str(release_path),
            "--ledger",
            str(path),
            "--max-lag-minutes",
            "360",
        ],
    )
    assert freshness.main() == 0
    output = json.loads(capsys.readouterr().out)
    assert output["requires_writer"] is False
    assert output["reason"] == "release complete"
    assert path.read_bytes() == original


def test_series04_read_only_admission_does_not_hold_or_bypass_the_writer_lock() -> None:
    data = yaml.safe_load(WORKFLOW_04.read_text(encoding="utf-8"))
    assert "concurrency" not in data
    assert set(data["jobs"]) == {"scheduled-admission", "exact-control-plane"}
    admission = data["jobs"]["scheduled-admission"]
    writer = data["jobs"]["exact-control-plane"]
    assert admission["permissions"] == {"contents": "read", "actions": "read"}
    assert admission["concurrency"]["group"].startswith("lordchrist-quiz-s04-admission-")
    assert admission["concurrency"]["cancel-in-progress"] is False
    assert writer["concurrency"] == {
        "group": "lordchrist-telegram-publisher",
        "cancel-in-progress": False,
        "queue": "max",
    }
    assert writer["needs"] == "scheduled-admission"
    assert "needs.scheduled-admission.result == 'success'" in writer["if"]
    assert "needs.scheduled-admission.outputs.requires_writer == 'true'" in writer["if"]
    assert "needs.scheduled-admission.result == 'skipped'" in writer["if"]
    assert "github.event_name == 'workflow_dispatch'" in writer["if"]
    assert "!cancelled()" in writer["if"]

    read_only = json.dumps(admission)
    assert "secrets." not in read_only
    assert "git push" not in read_only
    assert "send-once" not in read_only
    assert "skip-expired" not in read_only
    assert all(
        step.get("with", {}).get("persist-credentials") is False
        for step in admission["steps"]
        if step.get("uses", "").startswith("actions/checkout@")
    )
    assert "--require-execution-authorized" in read_only
    assert "telegram_publication_freshness admission" in read_only
    assert "telegram_github_quality_gate" in read_only
    runs = [step.get("run", "") for step in writer["steps"]]
    assert sum("--wait-seconds 0" in run for run in runs) == 2
    assert any("skip-expired" in run for run in runs)
    assert any("send-once" in run for run in runs)


def test_exact_external_slot_never_substitutes_a_later_due_quiz() -> None:
    release = load_release(quiz.series_runtime_path(SERIES_04))
    ledger = initialize_ledger(release)
    first, second = release.items[:2]
    ledger.entries[first.publication_id].state = "skipped"
    original = ledger.model_dump_json()
    decision = next_publication_freshness(
        release,
        ledger,
        now=second.scheduled_at,
        expected_publication_id=first.publication_id,
        recover_stale_predecessors=True,
        max_lag_minutes=360,
    )
    assert not decision.eligible
    assert decision.reason == "requested_publication_is_not_strict_next"
    assert ledger.model_dump_json() == original
    due = next_publication_freshness(
        release, ledger, now=second.scheduled_at, expected_publication_id=second.publication_id, max_lag_minutes=360
    )
    assert due.eligible and due.publication_id == second.publication_id


def test_exact_external_slot_previews_expired_predecessor_but_not_ambiguous_effect() -> None:
    release = load_release(quiz.series_runtime_path(SERIES_04))
    ledger = initialize_ledger(release)
    first, second = release.items[:2]
    original = ledger.model_dump_json()
    decision = next_publication_freshness(
        release,
        ledger,
        now=second.scheduled_at,
        expected_publication_id=second.publication_id,
        recover_stale_predecessors=True,
        max_lag_minutes=360,
    )
    assert decision.eligible and decision.publication_id == second.publication_id
    assert ledger.model_dump_json() == original
    ledger.entries[first.publication_id].state = "failed"
    ledger.entries[first.publication_id].provider_effect = "not_dispatched"
    original = ledger.model_dump_json()
    decision = next_publication_freshness(
        release,
        ledger,
        now=second.scheduled_at,
        expected_publication_id=second.publication_id,
        recover_stale_predecessors=True,
        max_lag_minutes=360,
    )
    assert not decision.eligible
    assert "strict queue blocked" in decision.reason
    assert ledger.model_dump_json() == original


def test_external_slot_is_bound_before_state_mutation_and_rechecked_after_expired_skip() -> None:
    workflow = yaml.safe_load(WORKFLOW_04.read_text(encoding="utf-8"))
    steps = workflow["jobs"]["exact-control-plane"]["steps"]
    gate = next(step for step in steps if step.get("id") == "gate")
    assert "publish-exact-slot)" in gate["run"]
    assert "PUBLISH-SLOT:@lordchrist:$SERIES_ID:$PUBLICATION_ID" in gate["run"]
    assert 'EXACT_SLOT_ID="$PUBLICATION_ID"' in gate["run"]
    slot = next(step for step in steps if step.get("id") == "exact_slot")
    skip = next(step for step in steps if "skip-expired" in step.get("run", ""))
    due = next(step for step in steps if step.get("id") == "due")
    preflight = next(step for step in steps if step.get("name") == "Fresh exact target preflight")
    assert steps.index(gate) < steps.index(slot) < steps.index(skip) < steps.index(due) < steps.index(preflight)
    assert "--recover-stale-predecessors" in slot["run"]
    assert "skip-expired" not in slot["run"]
    assert "steps.exact_slot.outputs.eligible == 'true'" in skip["if"]
    assert "steps.exact_slot.outputs.eligible == 'true'" in due["if"]
    assert 'exact_args=(--publication-id "$EXPECTED_PUBLICATION_ID")' in due["run"]
    assert "steps.due.outputs.due == 'true'" in preflight["if"]
