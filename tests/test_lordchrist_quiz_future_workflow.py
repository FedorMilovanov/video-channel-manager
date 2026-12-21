"""End-to-end and contract verification for the future QUIZ publisher workflow.

Verifies before activation that:
1. ``.github/workflows/lordchrist-quiz-future-poster.yml`` connects to the
   existing canonical publisher under the shared ``lordchrist-telegram-publisher``
   lock and preserves HOLD (no schedule until accepted and activated).
2. Editorial approval provenance is checked once at exact-release admission
   (``build_series_runtime`` / ``validate_series(require_release_authorized=True)``
   + ``series_state_init``) and is not re-fetched on every published slot.
3. Successful end-to-end send persists a durable receipt in the ledger and
   advances strict-next to the following slot.
4. An uncertain provider outcome (``may_exist``) persists ``unknown`` and
   blocks any replay for both the affected slot and subsequent slots.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
import yaml
from _workflow_actions import assert_actions_pinned
from video_channel_manager import lordchrist_quiz as quiz
from video_channel_manager import telegram_editorial_hold as editorial_hold
from video_channel_manager.telegram_channel_profile import TelegramChannelProfile, load_channel_profile
from video_channel_manager.telegram_multichannel_cli import _state_git
from video_channel_manager.telegram_multichannel_cli import main as cli_main
from video_channel_manager.telegram_multichannel_outcome import GenericProviderOutcome
from video_channel_manager.telegram_multichannel_release import GenericReleaseQueue, save_release
from video_channel_manager.telegram_multichannel_state import (
    GenericLedgerEntry,
    GenericPublicationLedger,
    load_ledger,
    prepare_next,
    save_ledger,
)
from video_channel_manager.telegram_multichannel_transport import (
    GenericPollPayload,
    GenericSendReceipt,
    GenericTargetProof,
)
from video_channel_manager.telegram_publication_freshness import next_publication_freshness
from video_channel_manager.telegram_release_review import authorize_release_candidate
from video_channel_manager.telegram_target_binding import load_target_binding
from video_channel_manager.telegram_transport import TelegramApiError

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW_PATH = ROOT / ".github/workflows/lordchrist-quiz-future-poster.yml"
SERIES_ID = "lordchrist-quiz-series-05"
FIRST_SLOT_ID = "lordchrist-quiz-s05-matthew1-missing-kings"
SECOND_SLOT_ID = "lordchrist-quiz-s05-origen-chrysostom-star"
GITHUB_SHA = "a" * 40
WORKFLOW_SHA = "b" * 40


def _signoff_payload(series: quiz.LordchristQuizSeriesSpec) -> dict[str, Any]:
    items = []
    for spec in series.items:
        item_review: dict[str, Any] = {
            "publication_id": spec.publication_id,
            "source_sha256": quiz.spec_source_sha256(spec),
            "status": "approved",
            "reviewer_type": "human",
            "reviewed_by": "IndependentHumanReviewer",
            "prepared_by": "AuthorBot",
            "review_url": "https://github.com/FedorMilovanov/video-channel-manager/pull/1342#pullrequestreview-9990001",
            "russian_reader_checked": True,
            "single_correct_answer_checked": True,
            "three_distractors_checked": True,
            "post_vote_explanation_checked": True,
        }
        if spec.scripture_references:
            item_review["scripture_context_checked"] = True
        if spec.historical_references:
            item_review["source_context_checked"] = True
        items.append(item_review)
    return {
        "schema_name": "video-channel-manager.lordchrist-quiz-editorial-signoff",
        "schema_version": 1,
        "series_id": series.series_id,
        "approval_state": "independent_human_approved",
        "items": items,
    }


def _setup_isolated_quiz_env(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> tuple[Path, Path, Path, GenericReleaseQueue, Path]:
    """Create an isolated QUIZ_DIR + protected bare-git state checkout for Series 05."""
    quiz_dir = tmp_path / "quiz"
    quiz_dir.mkdir(parents=True, exist_ok=True)
    src_quiz_dir = ROOT / "content/telegram/lordchrist/quiz"
    for filename in (
        f"{SERIES_ID}.json",
        "lordchrist-quiz-series-03.json",
        "lordchrist-quiz-series-03-runtime.json",
        "lordchrist-quiz-series-04.json",
        "lordchrist-quiz-series-04-runtime.json",
        "lordchrist-quiz-series-04-editorial-signoff.json",
    ):
        shutil.copy2(src_quiz_dir / filename, quiz_dir / filename)

    series = quiz.load_quiz_series(quiz_dir / f"{SERIES_ID}.json")
    signoff_path = quiz_dir / f"{SERIES_ID}-editorial-signoff.json"
    signoff_path.write_text(json.dumps(_signoff_payload(series), indent=2) + "\n", encoding="utf-8")

    monkeypatch.setattr(quiz, "QUIZ_DIR", quiz_dir)

    profile = load_channel_profile(quiz.PROFILE_PATH)
    binding = load_target_binding(quiz.BINDING_PATH, profile)
    candidate = quiz.build_series_candidate(profile, series, binding)
    release = authorize_release_candidate(
        candidate,
        profile=profile,
        binding=binding,
        expected_candidate_sha256=candidate.candidate_digest(),
        reviewed_by="IndependentHumanReviewer",
        reviewed_at=datetime(2026, 12, 20, 20, 0, tzinfo=UTC),
    )
    release_path = quiz_dir / f"{SERIES_ID}-runtime.json"
    save_release(release_path, release)

    origin = tmp_path / "state-origin.git"
    origin.mkdir()
    _state_git(origin, "init", "--bare")

    state_checkout = tmp_path / "state-checkout"
    state_checkout.mkdir()
    _state_git(state_checkout, "init")
    _state_git(state_checkout, "config", "user.name", "Offline Test")
    _state_git(state_checkout, "config", "user.email", "offline@example.test")
    _state_git(state_checkout, "checkout", "-b", profile.state_branch)

    def verify_offline_origin(checkout: Path) -> None:
        assert Path(_state_git(checkout, "remote", "get-url", "origin")).resolve() == origin.resolve()

    monkeypatch.setattr("video_channel_manager.telegram_multichannel_cli._require_state_origin", verify_offline_origin)
    orig_is_auth = editorial_hold._is_authorized_quiz_series_release
    monkeypatch.setattr(
        editorial_hold,
        "_is_authorized_quiz_series_release",
        lambda rel: (rel.release_id == release.release_id and rel.digest == release.digest) or orig_is_auth(rel),
    )

    # Seed genuine historical quiz ledgers (city-of-palms + series 01..04) so
    # production history and S04 selector checks run without mocking.
    s04_published_msg_ids = {
        "lordchrist-quiz-s04-ark-right-order": 1639,
        "lordchrist-quiz-s04-bronze-serpent": 1641,
        "lordchrist-quiz-s04-isaac-return": 1646,
        "lordchrist-quiz-s04-david-bread": 1649,
        "lordchrist-quiz-s04-faith-and-works": 1655,
    }
    history_rels: list[str] = []
    for old_id in ("lordchrist-quiz-city-of-palms", *(f"lordchrist-quiz-series-{i:02d}" for i in range(1, 5))):
        old_runtime_path = (
            quiz.runtime_path(old_id) if old_id == "lordchrist-quiz-city-of-palms" else quiz.series_runtime_path(old_id)
        )
        old_release = quiz.load_quiz_release(old_runtime_path)
        entries: dict[str, GenericLedgerEntry] = {}
        for item in old_release.items:
            if old_id == "lordchrist-quiz-series-04":
                msg_id = s04_published_msg_ids.get(item.publication_id)
                if msg_id is not None:
                    ts = item.scheduled_at.astimezone(UTC)
                    entries[item.publication_id] = GenericLedgerEntry(
                        publication_id=item.publication_id,
                        provider_payload_sha256=item.payload.provider_payload_sha256,
                        state="published",
                        provider_effect="verified",
                        intent_id=f"s04-intent-{msg_id:010d}",
                        dispatch_mode="scheduled",
                        workflow_run_id="47105795731",
                        workflow_run_attempt="1",
                        github_sha=GITHUB_SHA,
                        github_workflow_sha=WORKFLOW_SHA,
                        attempted_at_utc=ts,
                        published_at_utc=ts,
                        message_id=msg_id,
                        message_url=f"https://t.me/lordchrist/{msg_id}",
                        actual_chat_id=old_release.chat_id,
                        actual_chat_username="lordchrist",
                        bot_id=old_release.bot_id,
                        bot_username=old_release.bot_username,
                    )
                else:
                    entries[item.publication_id] = GenericLedgerEntry(
                        publication_id=item.publication_id,
                        provider_payload_sha256=item.payload.provider_payload_sha256,
                        state="skipped",
                    )
            else:
                entries[item.publication_id] = GenericLedgerEntry(
                    publication_id=item.publication_id,
                    provider_payload_sha256=item.payload.provider_payload_sha256,
                    state="pending",
                )
        old_ledger = GenericPublicationLedger(
            schema_name="video-channel-manager.telegram-generic-publication-ledger",
            schema_version=1,
            release_digest=old_release.digest,
            release_id=old_release.release_id,
            project_key=old_release.project_key,
            channel_username=old_release.channel_username,
            profile_sha256=old_release.profile_sha256,
            entries=entries,
        )
        old_rel = quiz.series_ledger_relative_path(old_id)
        save_ledger(state_checkout / old_rel, old_ledger)
        history_rels.append(old_rel)
    _state_git(state_checkout, "add", "--", *history_rels)
    _state_git(state_checkout, "commit", "--no-gpg-sign", "-m", "Seed genuine historical quiz ledgers")

    ledger_path = quiz.series_state_init(SERIES_ID, state_checkout)
    ledger_rel = quiz.series_ledger_relative_path(SERIES_ID)
    _state_git(state_checkout, "add", "--", ledger_rel)
    _state_git(state_checkout, "commit", "--no-gpg-sign", "-m", "Initialize Series 05 ledger")
    _state_git(state_checkout, "remote", "add", "origin", str(origin))
    _state_git(state_checkout, "push", "origin", profile.state_branch)

    return quiz_dir, release_path, state_checkout, release, ledger_path


def _commit_and_push_intent(
    state_checkout: Path,
    release: GenericReleaseQueue,
    run_id: str,
    attempt: str,
    envelope_path: Path,
    target_proof_path: Path,
) -> None:
    ledger_rel = quiz.series_ledger_relative_path(SERIES_ID)
    evidence_rel = f"content/telegram/lordchrist/quiz-series-dispatches/{run_id}-{attempt}"
    evidence_dir = state_checkout / evidence_rel
    evidence_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(envelope_path, evidence_dir / "dispatch.json")
    shutil.copy2(target_proof_path, evidence_dir / "target-proof.json")
    _state_git(state_checkout, "add", "--", ledger_rel, evidence_rel)
    _state_git(state_checkout, "commit", "--no-gpg-sign", "-m", f"Intent {run_id}/{attempt}")
    _state_git(state_checkout, "push", "origin", "HEAD:state/lordchrist-telegram")


def _target_proof(now: datetime) -> GenericTargetProof:
    profile = load_channel_profile(quiz.PROFILE_PATH)
    binding = load_target_binding(quiz.BINDING_PATH, profile)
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
        chat_title="Господь Иисус Христос",
        chat_type="channel",
        member_status="administrator",
        can_post_messages=True,
        checked_at_utc=now,
    )


def test_future_quiz_workflow_contract_and_shared_lock() -> None:
    workflow_text = WORKFLOW_PATH.read_text(encoding="utf-8")
    parsed = yaml.safe_load(workflow_text)
    pins = assert_actions_pinned(workflow_text, source="lordchrist-quiz-future-poster.yml")
    assert any(pin.action == "actions/upload-artifact" for pin in pins)

    # Remains on HOLD: no recurring schedule and no retroactive catch-up.
    on_block = parsed.get("on", parsed.get(True))
    assert "schedule" not in on_block
    assert "- cron:" not in workflow_text
    assert "workflow_dispatch" in on_block

    # Exact dispatch interface compatible with cloud dispatch controller (#1336).
    inputs = on_block["workflow_dispatch"]["inputs"]
    assert set(inputs["operation"]["options"]) == {
        "validate",
        "initialize-state",
        "publish",
        "publish-exact-slot",
        "reconcile-outcome",
    }
    for name in ("series_id", "confirm", "publication_id", "release_digest", "source_main_sha", "source_run_id"):
        assert name in inputs

    # Connected to the canonical publisher under the shared channel lock.
    job = parsed["jobs"]["exact-control-plane"]
    assert job["concurrency"] == {
        "group": "lordchrist-telegram-publisher",
        "cancel-in-progress": False,
        "queue": "max",
    }
    assert job["runs-on"] == "ubuntu-24.04"
    assert "telegram_channel_cli preflight" in workflow_text
    assert "telegram_multichannel_cli prepare" in workflow_text
    assert "telegram_multichannel_cli send-once" in workflow_text
    assert "telegram_multichannel_cli apply-outcome" in workflow_text
    assert "telegram_lordchrist_quiz_outcome_artifact prove" in workflow_text

    # Single-admission provenance gate vs per-slot admitted check.
    gate_run = next(step["run"] for step in job["steps"] if step.get("id") == "gate")
    assert "validate-series" in gate_run
    assert "--require-release-authorized" in gate_run
    assert "validate-admitted-slot" in gate_run
    assert 'series_num="${BASH_REMATCH[1]}"' in gate_run
    assert "lordchrist-quiz-s${series_num}-" in gate_run

    # CAS checks on all 5 state commit points + symlink/missing-outcome/release_digest guards.
    gate_run = next(step["run"] for step in job["steps"] if step.get("id") == "gate")
    init_run = next(step["run"] for step in job["steps"] if step.get("name") == "Initialize exact quiz series state")
    skip_run = next(
        step["run"]
        for step in job["steps"]
        if step.get("name") == "Require initialized series state and skip expired quizzes"
    )
    persist_run = next(step["run"] for step in job["steps"] if step.get("id") == "persist_intent")
    apply_run = next(
        step["run"]
        for step in job["steps"]
        if step.get("name") == "Apply exact outcome and persist terminal or blocking state"
    )
    reconcile_run = next(
        step["run"]
        for step in job["steps"]
        if step.get("name") == "Reconcile archived quiz outcome without provider access"
    )
    assert 'if [[ -L "$spec_path" || -L "$release_path" ]]' in gate_run
    assert "initialize-state requires existing non-symlink series spec and runtime" in gate_run
    assert "reconcile-outcome requires existing non-symlink series spec and runtime" in gate_run
    assert 'STATE_BASE_SHA="$(git -C "$STATE_DIR" rev-parse HEAD)"' in gate_run
    assert 'echo "state_base_sha=$STATE_BASE_SHA" >> "$GITHUB_OUTPUT"' in gate_run
    assert "load_quiz_release(sys.argv[1])" not in gate_run
    assert "load_quiz_release(Path(sys.argv[1]))" in gate_run
    exact_slot_run = next(
        step["run"]
        for step in job["steps"]
        if step.get("name") == "Prove requested exact slot is still due before changing state"
    )
    prove_run = next(
        step["run"]
        for step in job["steps"]
        if step.get("name") == "Prove and download exact archived quiz provider outcome"
    )
    assert '[[ "$current_state_sha" == "${{ steps.gate.outputs.state_base_sha }}" ]]' in exact_slot_run
    assert '[[ "$current_state_sha" == "${{ steps.gate.outputs.state_base_sha }}" ]]' in skip_run
    assert '! -L "$evidence_dir"' in prove_run
    assert '! -L "$dispatch"' in prove_run
    assert 'if [[ -e "$evidence_abs_dir" || -L "$evidence_abs_dir" ]]' in persist_run
    assert (
        'if [[ -e "$STATE_DIR/$evidence_rel_dir/outcome.json" || -L "$STATE_DIR/$evidence_rel_dir/outcome.json" ]]'
        in apply_run
    )
    # Execute the exact inline release-digest extractor used by gate_run against a real release file.
    sample_release = (
        ROOT / "content/telegram/lordchrist/quiz/archived-old-queues/lordchrist-quiz-city-of-palms-runtime.json"
    )
    digest_proc = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import sys; from pathlib import Path; "
                "from video_channel_manager.lordchrist_quiz import load_quiz_release; "
                "print(load_quiz_release(Path(sys.argv[1])).digest)"
            ),
            str(sample_release),
        ],
        capture_output=True,
        text=True,
        check=True,
        env={**os.environ, "PYTHONPATH": str(ROOT / "src")},
    )
    assert digest_proc.stdout.strip() == quiz.load_quiz_release(sample_release).digest
    for step_run in (init_run, skip_run, persist_run, apply_run, reconcile_run):
        assert '[[ "$remote_before" == "$parent_sha" ]]' in step_run
    assert '[[ ! -L "$OUTCOME_PATH" && -f "$OUTCOME_PATH" ]]' in apply_run
    assert "diff --cached --quiet" in apply_run

    # Reconcile steps must never receive bot tokens or secrets and must not block on unrelated CI.
    ci_gate_step = next(
        step
        for step in job["steps"]
        if step.get("name") == "Require exact current-main CI before any state or provider work"
    )
    assert "initialize-state" in ci_gate_step["if"]
    assert "publish" in ci_gate_step["if"]
    assert "!= 'validate'" not in ci_gate_step["if"]
    reconcile_steps = [
        step
        for step in job["steps"]
        if "reconcile" in step.get("name", "").lower() or "archived quiz" in step.get("name", "").lower()
    ]
    for step in reconcile_steps:
        dumped = yaml.safe_dump(step)
        assert "LORDCHRIST_TELEGRAM_BOT_TOKEN" not in dumped
        assert "secrets." not in dumped

    # Series 05 stays strictly on HOLD on branch right now (no runtime file yet).
    with pytest.raises(ValueError):
        quiz.validate_series(SERIES_ID, require_release_authorized=True)
    with pytest.raises(ValueError):
        quiz.validate_admitted_series_slot(SERIES_ID, ROOT / ".nonexistent-state")


def test_approval_checked_once_at_exact_release_admission_not_per_slot(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    signoff_calls = 0
    orig_signoff = quiz.require_future_series_editorial_signoff

    def counting_signoff(series: quiz.LordchristQuizSeriesSpec) -> None:
        nonlocal signoff_calls
        if series.series_id == SERIES_ID:
            signoff_calls += 1
            return
        orig_signoff(series)

    monkeypatch.setattr(quiz, "require_future_series_editorial_signoff", counting_signoff)
    quiz_dir, _release_path, state_checkout, release, ledger_path = _setup_isolated_quiz_env(monkeypatch, tmp_path)

    # Step 1: Admitting the exact release checks full provenance once.
    quiz.validate_series(SERIES_ID, require_release_authorized=True)
    assert signoff_calls == 1

    # Step 2: Subsequent per-slot checks validate the sealed runtime + initialized
    # protected ledger without re-running GitHub approval provenance on every slot.
    signoff_calls = 0
    for _ in range(3):
        result = quiz.validate_admitted_series_slot(
            SERIES_ID,
            state_checkout,
            expected_release_digest=release.digest,
        )
        assert result["release_digest"] == release.digest
        assert result["ledger_states"] == {"pending": 10}
    assert (
        quiz.main(
            [
                "validate-admitted-slot",
                "--series-id",
                SERIES_ID,
                "--state-checkout",
                str(state_checkout),
                "--expected-release-digest",
                release.digest,
            ]
        )
        == 0
    )
    assert signoff_calls == 0

    # Negative: wrong expected_release_digest fails closed.
    with pytest.raises(ValueError, match="release_digest differs"):
        quiz.validate_admitted_series_slot(
            SERIES_ID,
            state_checkout,
            expected_release_digest="sha256:" + "0" * 64,
        )

    # Negative: tampering with spec after admission fails closed.
    spec_path = quiz_dir / f"{SERIES_ID}.json"
    raw_spec = json.loads(spec_path.read_text(encoding="utf-8"))
    raw_spec["items"][0]["question"] = raw_spec["items"][0]["question"] + "!"
    spec_path.write_text(json.dumps(raw_spec, ensure_ascii=False, indent=2), encoding="utf-8")
    with pytest.raises(ValueError, match="does not match the checked-in spec"):
        quiz.validate_admitted_series_slot(SERIES_ID, state_checkout)

    # Restore spec and verify HOLD fails closed.
    shutil.copy2(ROOT / "content/telegram/lordchrist/quiz" / f"{SERIES_ID}.json", spec_path)
    monkeypatch.setattr(
        "video_channel_manager.telegram_editorial_hold._is_authorized_quiz_series_release",
        lambda _rel: False,
    )
    with pytest.raises(ValueError, match="owner-authorized rollout"):
        quiz.validate_admitted_series_slot(SERIES_ID, state_checkout)

    # Restore allowlist and verify tampered ledger fails closed.
    monkeypatch.setattr(
        "video_channel_manager.telegram_editorial_hold._is_authorized_quiz_series_release",
        lambda rel: rel.release_id == release.release_id and rel.digest == release.digest,
    )
    raw_ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
    raw_ledger["release_digest"] = "sha256:" + "f" * 64
    ledger_path.write_text(json.dumps(raw_ledger, indent=2), encoding="utf-8")
    with pytest.raises(ValueError):
        quiz.validate_admitted_series_slot(SERIES_ID, state_checkout)


@pytest.mark.parametrize(
    "case",
    [
        "non_future_series",
        "wrong_release_id",
        "unauthorized_release",
        "profile_digest_mismatch",
        "target_mismatch",
        "writes_disabled",
        "missing_signoff",
        "signoff_symlink",
        "non_dict_signoff",
        "wrong_signoff_series",
        "non_dict_review_item",
        "self_reviewed_item",
        "invalid_review_url",
        "tampered_release_items",
        "missing_historical_context",
        "missing_mixed_source_scripture",
        "missing_ledger",
        "ledger_is_directory",
        "ledger_parent_symlink",
    ],
)
def test_validate_admitted_series_slot_negative_cases(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    case: str,
) -> None:
    if case == "non_future_series":
        with pytest.raises(ValueError, match="future series 05\\+"):
            quiz.validate_admitted_series_slot("lordchrist-quiz-series-04", tmp_path)
        return

    monkeypatch.setattr(quiz, "require_future_series_editorial_signoff", lambda _s: None)
    quiz_dir, release_path, state_checkout, release, ledger_path = _setup_isolated_quiz_env(monkeypatch, tmp_path)
    signoff_path = quiz_dir / f"{SERIES_ID}-editorial-signoff.json"

    if case == "wrong_release_id":
        bad = release.model_copy(update={"release_id": "lordchrist-quiz-series-05-v2"})
        monkeypatch.setattr(quiz, "load_quiz_release", lambda _p: bad)
    elif case == "unauthorized_release":
        profile = load_channel_profile(quiz.PROFILE_PATH)
        binding = load_target_binding(quiz.BINDING_PATH, profile)
        series = quiz.load_quiz_series(quiz_dir / f"{SERIES_ID}.json")
        save_release(release_path, quiz.build_series_candidate(profile, series, binding))
    elif case == "profile_digest_mismatch":
        bad = release.model_copy(update={"profile_sha256": "sha256:" + "0" * 64})
        monkeypatch.setattr(quiz, "load_quiz_release", lambda _p: bad)
    elif case == "target_mismatch":
        bad = release.model_copy(update={"chat_id": -1009999999999})
        monkeypatch.setattr(quiz, "load_quiz_release", lambda _p: bad)
    elif case == "writes_disabled":
        profile = load_channel_profile(quiz.PROFILE_PATH).model_copy(update={"provider_writes_authorized": False})
        monkeypatch.setattr(quiz, "load_channel_profile", lambda _p: profile)
    elif case == "missing_signoff":
        signoff_path.unlink()
    elif case == "signoff_symlink":
        target = tmp_path / "signoff-target.json"
        target.write_text(signoff_path.read_text(encoding="utf-8"), encoding="utf-8")
        signoff_path.unlink()
        signoff_path.symlink_to(target)
    elif case == "non_dict_signoff":
        signoff_path.write_text("[]\n", encoding="utf-8")
    elif case == "wrong_signoff_series":
        raw = json.loads(signoff_path.read_text(encoding="utf-8"))
        raw["series_id"] = "lordchrist-quiz-series-06"
        signoff_path.write_text(json.dumps(raw), encoding="utf-8")
    elif case == "non_dict_review_item":
        raw = json.loads(signoff_path.read_text(encoding="utf-8"))
        raw["items"][0] = "invalid"
        signoff_path.write_text(json.dumps(raw), encoding="utf-8")
    elif case == "self_reviewed_item":
        raw = json.loads(signoff_path.read_text(encoding="utf-8"))
        raw["items"][0]["reviewed_by"] = raw["items"][0]["prepared_by"]
        signoff_path.write_text(json.dumps(raw), encoding="utf-8")
    elif case == "invalid_review_url":
        raw = json.loads(signoff_path.read_text(encoding="utf-8"))
        raw["items"][0]["review_url"] = (
            "https://github.com/FedorMilovanov/video-channel-manager/pull/0#pullrequestreview-0"
        )
        signoff_path.write_text(json.dumps(raw), encoding="utf-8")
    elif case == "tampered_release_items":
        bad = release.model_copy(update={"items": tuple(reversed(release.items))})
        monkeypatch.setattr(quiz, "load_quiz_release", lambda _p: bad)
    elif case == "missing_historical_context":
        raw = json.loads(signoff_path.read_text(encoding="utf-8"))
        series = quiz.load_quiz_series(quiz_dir / f"{SERIES_ID}.json")
        hist_idx = next(i for i, item in enumerate(series.items) if item.historical_references)
        raw["items"][hist_idx]["source_context_checked"] = False
        signoff_path.write_text(json.dumps(raw), encoding="utf-8")
    elif case == "missing_mixed_source_scripture":
        raw = json.loads(signoff_path.read_text(encoding="utf-8"))
        series = quiz.load_quiz_series(quiz_dir / f"{SERIES_ID}.json")
        mixed_idx = next(
            i for i, item in enumerate(series.items) if item.historical_references and item.scripture_references
        )
        raw["items"][mixed_idx]["scripture_context_checked"] = False
        signoff_path.write_text(json.dumps(raw), encoding="utf-8")
    elif case == "missing_ledger":
        ledger_path.unlink()
    elif case == "ledger_is_directory":
        ledger_path.unlink()
        ledger_path.mkdir()
    elif case == "ledger_parent_symlink":
        alt_dir = tmp_path / "alt-quiz-state"
        alt_dir.mkdir()
        shutil.copy2(ledger_path, alt_dir / ledger_path.name)
        shutil.rmtree(ledger_path.parent)
        ledger_path.parent.symlink_to(alt_dir)

    with pytest.raises(ValueError):
        quiz.validate_admitted_series_slot(SERIES_ID, state_checkout)


def test_e2e_successful_send_persists_durable_receipt_via_cli(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _, release_path, state_checkout, release, ledger_path = _setup_isolated_quiz_env(monkeypatch, tmp_path)
    profile = load_channel_profile(quiz.PROFILE_PATH)
    monkeypatch.setenv(profile.bot_token_env, "123456:offline-test-token")

    slot_time = datetime(2026, 12, 21, 10, 5, tzinfo=UTC)  # 13:05 MSK (first S05 slot)
    due = next_publication_freshness(release, load_ledger(ledger_path, release), now=slot_time, max_lag_minutes=360)
    assert due.eligible is True
    assert due.publication_id == FIRST_SLOT_ID

    target_proof_path = tmp_path / "target-proof.json"
    target_proof_path.write_text(_target_proof(slot_time).model_dump_json(indent=2), encoding="utf-8")
    envelope_path = tmp_path / "dispatch.json"
    outcome_path = tmp_path / "outcome.json"

    monkeypatch.setattr(
        "video_channel_manager.telegram_multichannel_cli.prepare_next",
        lambda *args, **kwargs: prepare_next(*args, **{**kwargs, "now": slot_time}),
    )
    monkeypatch.setattr(
        "video_channel_manager.telegram_multichannel_cli._preflight_release_target",
        lambda *_args, **_kwargs: _target_proof(slot_time),
    )
    monkeypatch.setattr(
        "video_channel_manager.telegram_multichannel_cli.publication_freshness",
        lambda rel, pub_id, *, now=None, max_lag_minutes=360: next_publication_freshness(
            rel, load_ledger(ledger_path, rel), now=slot_time, max_lag_minutes=max_lag_minutes
        ),
    )

    send_calls: list[str] = []

    def fake_send_poll_once(
        prof: TelegramChannelProfile,
        tgt: GenericTargetProof,
        payload: GenericPollPayload,
        *,
        token: str,
        now: datetime | None = None,
    ) -> GenericSendReceipt:
        send_calls.append(payload.publication_id)
        return GenericSendReceipt(
            schema_name="video-channel-manager.telegram-generic-send-receipt",
            schema_version=1,
            project_key=prof.project_key,
            publication_id=payload.publication_id,
            provider_payload_sha256=payload.provider_payload_sha256,
            chat_id=tgt.chat_id,
            chat_username=tgt.chat_username,
            message_id=905001,
            message_url="https://t.me/lordchrist/905001",
            verified_at_utc=slot_time,
        )

    monkeypatch.setattr("video_channel_manager.telegram_multichannel_cli.send_poll_once", fake_send_poll_once)

    # 1. Prepare exact slot intent
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "telegram_multichannel_cli",
            "prepare",
            "--profile",
            str(quiz.PROFILE_PATH),
            "--release",
            str(release_path),
            "--ledger",
            str(ledger_path),
            "--target-proof",
            str(target_proof_path),
            "--mode",
            "manual",
            "--publication-id",
            FIRST_SLOT_ID,
            "--run-id",
            "5001",
            "--run-attempt",
            "1",
            "--github-sha",
            GITHUB_SHA,
            "--github-workflow-sha",
            WORKFLOW_SHA,
            "--envelope-output",
            str(envelope_path),
        ],
    )
    assert cli_main() == 0
    assert load_ledger(ledger_path, release).entries[FIRST_SLOT_ID].state == "dispatching"
    _commit_and_push_intent(state_checkout, release, "5001", "1", envelope_path, target_proof_path)

    # 2. Send once through the canonical runtime
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "telegram_multichannel_cli",
            "send-once",
            "--profile",
            str(quiz.PROFILE_PATH),
            "--release",
            str(release_path),
            "--ledger",
            str(ledger_path),
            "--envelope",
            str(envelope_path),
            "--outcome-output",
            str(outcome_path),
        ],
    )
    assert cli_main() == 0
    assert send_calls == [FIRST_SLOT_ID]
    outcome = GenericProviderOutcome.model_validate_json(outcome_path.read_text(encoding="utf-8"))
    assert outcome.provider_effect == "verified"
    assert outcome.receipt is not None
    assert outcome.receipt.message_id == 905001

    # 3. Apply outcome and verify durable receipt in ledger
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "telegram_multichannel_cli",
            "apply-outcome",
            "--release",
            str(release_path),
            "--ledger",
            str(ledger_path),
            "--envelope",
            str(envelope_path),
            "--outcome",
            str(outcome_path),
        ],
    )
    assert cli_main() == 0

    persisted = load_ledger(ledger_path, release).entries[FIRST_SLOT_ID]
    assert persisted.state == "published"
    assert persisted.provider_effect == "verified"
    assert persisted.message_id == 905001
    assert persisted.message_url == "https://t.me/lordchrist/905001"
    assert persisted.published_at_utc == slot_time

    # 4. Re-sending or re-preparing the published slot is refused; strict-next moves to slot #2.
    replay_path = tmp_path / "replay-published.json"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "telegram_multichannel_cli",
            "prepare",
            "--profile",
            str(quiz.PROFILE_PATH),
            "--release",
            str(release_path),
            "--ledger",
            str(ledger_path),
            "--target-proof",
            str(target_proof_path),
            "--mode",
            "manual",
            "--publication-id",
            FIRST_SLOT_ID,
            "--run-id",
            "5099",
            "--run-attempt",
            "1",
            "--github-sha",
            GITHUB_SHA,
            "--github-workflow-sha",
            WORKFLOW_SHA,
            "--envelope-output",
            str(replay_path),
        ],
    )
    assert cli_main() == 3
    assert not replay_path.exists()
    assert send_calls == [FIRST_SLOT_ID]

    slot2_time = datetime(2026, 12, 23, 10, 5, tzinfo=UTC)
    next_due = next_publication_freshness(
        release, load_ledger(ledger_path, release), now=slot2_time, max_lag_minutes=360
    )
    assert next_due.eligible is True
    assert next_due.publication_id == SECOND_SLOT_ID


def test_e2e_uncertain_outcome_blocks_replay_for_same_and_next_slots(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _, release_path, state_checkout, release, ledger_path = _setup_isolated_quiz_env(monkeypatch, tmp_path)
    profile = load_channel_profile(quiz.PROFILE_PATH)
    monkeypatch.setenv(profile.bot_token_env, "123456:offline-test-token")

    slot_time = datetime(2026, 12, 21, 10, 5, tzinfo=UTC)
    target_proof_path = tmp_path / "target-proof.json"
    target_proof_path.write_text(_target_proof(slot_time).model_dump_json(indent=2), encoding="utf-8")
    envelope_path = tmp_path / "dispatch.json"
    outcome_path = tmp_path / "outcome.json"

    monkeypatch.setattr(
        "video_channel_manager.telegram_multichannel_cli.prepare_next",
        lambda *args, **kwargs: prepare_next(*args, **{**kwargs, "now": slot_time}),
    )
    monkeypatch.setattr(
        "video_channel_manager.telegram_multichannel_cli._preflight_release_target",
        lambda *_args, **_kwargs: _target_proof(slot_time),
    )
    monkeypatch.setattr(
        "video_channel_manager.telegram_multichannel_cli.publication_freshness",
        lambda rel, pub_id, *, now=None, max_lag_minutes=360: next_publication_freshness(
            rel, load_ledger(ledger_path, rel), now=slot_time, max_lag_minutes=max_lag_minutes
        ),
    )

    send_calls = 0

    def uncertain_send_poll_once(*_args: object, **_kwargs: object) -> GenericSendReceipt:
        nonlocal send_calls
        send_calls += 1
        raise TelegramApiError(
            "gateway timeout after POST sendPoll",
            provider_effect="may_exist",
            retryable=False,
        )

    monkeypatch.setattr("video_channel_manager.telegram_multichannel_cli.send_poll_once", uncertain_send_poll_once)

    # 1. Prepare and commit durable intent
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "telegram_multichannel_cli",
            "prepare",
            "--profile",
            str(quiz.PROFILE_PATH),
            "--release",
            str(release_path),
            "--ledger",
            str(ledger_path),
            "--target-proof",
            str(target_proof_path),
            "--mode",
            "manual",
            "--publication-id",
            FIRST_SLOT_ID,
            "--run-id",
            "5002",
            "--run-attempt",
            "1",
            "--github-sha",
            GITHUB_SHA,
            "--github-workflow-sha",
            WORKFLOW_SHA,
            "--envelope-output",
            str(envelope_path),
        ],
    )
    assert cli_main() == 0
    _commit_and_push_intent(state_checkout, release, "5002", "1", envelope_path, target_proof_path)

    # 2. send-once returns non-zero and records uncertain may_exist outcome
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "telegram_multichannel_cli",
            "send-once",
            "--profile",
            str(quiz.PROFILE_PATH),
            "--release",
            str(release_path),
            "--ledger",
            str(ledger_path),
            "--envelope",
            str(envelope_path),
            "--outcome-output",
            str(outcome_path),
        ],
    )
    exit_code = cli_main()
    assert exit_code != 0
    assert send_calls == 1

    outcome = GenericProviderOutcome.model_validate_json(outcome_path.read_text(encoding="utf-8"))
    assert outcome.provider_effect == "may_exist"
    assert outcome.retryable is False
    assert outcome.receipt is None

    # 3. Apply outcome -> durable unknown state blocks blind replay
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "telegram_multichannel_cli",
            "apply-outcome",
            "--release",
            str(release_path),
            "--ledger",
            str(ledger_path),
            "--envelope",
            str(envelope_path),
            "--outcome",
            str(outcome_path),
        ],
    )
    assert cli_main() == 0

    persisted = load_ledger(ledger_path, release).entries[FIRST_SLOT_ID]
    assert persisted.state == "unknown"
    assert persisted.provider_effect == "may_exist"
    assert persisted.message_id is None

    # 4. Blind replay of the same slot OR advancing to the next slot is completely blocked.
    replay_blocked = next_publication_freshness(
        release,
        load_ledger(ledger_path, release),
        now=datetime(2026, 12, 23, 10, 5, tzinfo=UTC),
        max_lag_minutes=360,
    )
    assert replay_blocked.eligible is False
    assert "unknown" in replay_blocked.reason or "unresolved" in replay_blocked.reason

    for target_slot in (FIRST_SLOT_ID, SECOND_SLOT_ID):
        replay_path = tmp_path / f"replay-{target_slot}.json"
        monkeypatch.setattr(
            sys,
            "argv",
            [
                "telegram_multichannel_cli",
                "prepare",
                "--profile",
                str(quiz.PROFILE_PATH),
                "--release",
                str(release_path),
                "--ledger",
                str(ledger_path),
                "--target-proof",
                str(target_proof_path),
                "--mode",
                "manual",
                "--publication-id",
                target_slot,
                "--run-id",
                "5003",
                "--run-attempt",
                "1",
                "--github-sha",
                GITHUB_SHA,
                "--github-workflow-sha",
                WORKFLOW_SHA,
                "--envelope-output",
                str(replay_path),
            ],
        )
        assert cli_main() == 5
        assert not replay_path.exists()

    # Also verify that calling send-once again on the consumed intent refuses replay.
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "telegram_multichannel_cli",
            "send-once",
            "--profile",
            str(quiz.PROFILE_PATH),
            "--release",
            str(release_path),
            "--ledger",
            str(ledger_path),
            "--envelope",
            str(envelope_path),
            "--outcome-output",
            str(tmp_path / "replay-outcome.json"),
        ],
    )
    with pytest.raises(ValueError):
        cli_main()

    assert send_calls == 1


def test_future_quiz_outcome_artifact_recovery_round_trip(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import hashlib
    import io
    import zipfile

    import video_channel_manager.telegram_lordchrist_quiz_outcome_artifact as outcome_art
    from video_channel_manager.telegram_multichannel_outcome import GenericProviderOutcome
    from video_channel_manager.telegram_multichannel_state import GenericDispatchEnvelope

    run_id = "61234000009"
    attempt = "1"
    pub_id = "lordchrist-quiz-s05-matthew1-missing-kings"
    release_id = "lordchrist-quiz-series-05-v1"
    payload_sha = "sha256:" + "3" * 64
    profile_sha = "sha256:" + "4" * 64
    release_sha = "sha256:" + "5" * 64
    now = datetime(2026, 12, 21, 10, 5, tzinfo=UTC)

    target = GenericTargetProof(
        schema_name="video-channel-manager.telegram-generic-target-proof",
        schema_version=1,
        project_key="lord-god-strength",
        channel_username="@lordchrist",
        profile_sha256=profile_sha,
        bot_id=8716602202,
        bot_username="preaching_mp3_bot",
        chat_id=-1001295216957,
        chat_username="lordchrist",
        chat_title="Господь Бог — Сила Моя",
        chat_type="channel",
        member_status="administrator",
        can_post_messages=True,
        checked_at_utc=now,
    )

    def _mk_dispatch(
        *,
        dispatch_pub_id: str = pub_id,
        dispatch_release_id: str = release_id,
    ) -> GenericDispatchEnvelope:
        return GenericDispatchEnvelope(
            schema_name="video-channel-manager.telegram-generic-dispatch",
            schema_version=1,
            release_digest=release_sha,
            release_id=dispatch_release_id,
            project_key="lord-god-strength",
            channel_username="@lordchrist",
            profile_sha256=profile_sha,
            publication_id=dispatch_pub_id,
            sequence=1,
            provider_payload_sha256=payload_sha,
            intent_id="intent-lordchrist-quiz-s05-test",
            dispatch_mode="manual",
            workflow_run_id=run_id,
            workflow_run_attempt=attempt,
            github_sha=GITHUB_SHA,
            github_workflow_sha=WORKFLOW_SHA,
            target=target,
            prepared_at_utc=now,
        )

    outcome = GenericProviderOutcome(
        schema_name="video-channel-manager.telegram-generic-provider-outcome",
        schema_version=1,
        publication_id=pub_id,
        provider_payload_sha256=payload_sha,
        intent_id="intent-lordchrist-quiz-s05-test",
        provider_effect="verified",
        receipt=GenericSendReceipt(
            schema_name="video-channel-manager.telegram-generic-send-receipt",
            schema_version=1,
            project_key="lord-god-strength",
            publication_id=pub_id,
            provider_payload_sha256=payload_sha,
            message_id=3101,
            message_url="https://t.me/lordchrist/3101",
            chat_id=-1001295216957,
            chat_username="lordchrist",
            verified_at_utc=now,
        ),
    )
    outcome_bytes = (outcome.model_dump_json(indent=2) + "\n").encode("utf-8")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(outcome_art.OUTCOME_FILENAME, outcome_bytes)
    archive_bytes = buf.getvalue()
    digest = "sha256:" + hashlib.sha256(archive_bytes).hexdigest()

    run_payload = {
        "run_attempt": 1,
        "head_branch": "main",
        "head_sha": GITHUB_SHA,
        "status": "completed",
        "conclusion": "failure",
        "path": f"{outcome_art.FUTURE_WORKFLOW_PATH}@main",
        "event": "workflow_dispatch",
    }
    jobs_payload = {
        "jobs": [
            {
                "steps": [
                    {"name": outcome_art.PERSIST_STEP, "conclusion": "success"},
                    {"name": outcome_art.SEND_STEP, "conclusion": "success"},
                    {"name": outcome_art.ARCHIVE_STEP, "conclusion": "success"},
                    {"name": outcome_art.FINAL_STATE_STEP, "conclusion": "failure"},
                ]
            }
        ]
    }
    artifacts_payload = {
        "artifacts": [
            {
                "id": 902,
                "name": outcome_art.artifact_name(run_id, attempt),
                "expired": False,
                "digest": digest,
                "size_in_bytes": len(archive_bytes),
                "workflow_run": {"id": int(run_id), "head_sha": GITHUB_SHA},
            }
        ]
    }

    proof = outcome_art.prove_provider_outcome_artifact(
        run_payload=run_payload,
        jobs_payload=jobs_payload,
        artifacts_payload=artifacts_payload,
        dispatch=_mk_dispatch(),
        source_run_id=run_id,
        source_run_attempt=attempt,
        requested_publication_id=pub_id,
        now=now,
    )
    assert proof.workflow_path == outcome_art.FUTURE_WORKFLOW_PATH
    assert proof.event == "workflow_dispatch"
    assert outcome_art.verify_provider_outcome_archive(archive_bytes, proof) == outcome_bytes

    # Exercise CLI prove -> fetch -> validate end-to-end for future series.
    dispatch_path = tmp_path / "dispatch.json"
    dispatch_path.write_text(_mk_dispatch().model_dump_json(indent=2), encoding="utf-8")
    proof_path = tmp_path / "proof.json"
    recovered_path = tmp_path / "recovered-outcome.json"

    def fake_json(url: str, *, token: str) -> dict[str, Any]:
        assert token == "gh-token"
        if "/jobs?" in url:
            return jobs_payload
        if "/artifacts?" in url:
            return artifacts_payload
        return run_payload

    monkeypatch.setattr(outcome_art, "_safe_github_json", fake_json)
    monkeypatch.setattr(outcome_art, "_safe_github_bytes", lambda url, *, token, max_bytes: archive_bytes)
    monkeypatch.setenv("GITHUB_REPOSITORY", "FedorMilovanov/video-channel-manager")
    monkeypatch.setenv("GH_TOKEN", "gh-token")

    assert (
        outcome_art.main(
            [
                "prove",
                "--dispatch",
                str(dispatch_path),
                "--source-run-id",
                run_id,
                "--source-run-attempt",
                attempt,
                "--publication-id",
                pub_id,
                "--proof-output",
                str(proof_path),
            ]
        )
        == 0
    )
    assert outcome_art.main(["fetch", "--proof", str(proof_path), "--outcome-output", str(recovered_path)]) == 0
    assert (
        outcome_art.main(
            [
                "validate",
                "--dispatch",
                str(dispatch_path),
                "--outcome",
                str(recovered_path),
                "--publication-id",
                pub_id,
            ]
        )
        == 0
    )
    assert json.loads(recovered_path.read_text(encoding="utf-8"))["receipt"]["message_id"] == 3101

    bad_proof = tmp_path / "bad-proof.json"
    bad_proof.write_text(
        proof.model_copy(update={"workflow_path": ".github/workflows/evil.yml"}).model_dump_json(),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="exact quiz provider-outcome proof"):
        outcome_art.main(["fetch", "--proof", str(bad_proof), "--outcome-output", str(tmp_path / "bad.json")])

    cross_scope_proof = tmp_path / "cross-scope-proof.json"
    cross_scope_proof.write_text(
        proof.model_copy(update={"publication_id": "lordchrist-quiz-s04-melchizedek-greater"}).model_dump_json(),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="future Series 05\\+ quiz workflow contract"):
        outcome_art.main(["fetch", "--proof", str(cross_scope_proof), "--outcome-output", str(tmp_path / "bad2.json")])

    with pytest.raises(ValueError, match="future quiz workflow contract"):
        outcome_art.prove_provider_outcome_artifact(
            run_payload={**run_payload, "event": "schedule"},
            jobs_payload=jobs_payload,
            artifacts_payload=artifacts_payload,
            dispatch=_mk_dispatch(),
            source_run_id=run_id,
            source_run_attempt=attempt,
            requested_publication_id=pub_id,
            now=now,
        )

    with pytest.raises(ValueError, match="future Series 05\\+ quiz item"):
        outcome_art.prove_provider_outcome_artifact(
            run_payload=run_payload,
            jobs_payload=jobs_payload,
            artifacts_payload=artifacts_payload,
            dispatch=_mk_dispatch(dispatch_pub_id="lordchrist-quiz-s04-melchizedek-greater"),
            source_run_id=run_id,
            source_run_attempt=attempt,
            requested_publication_id="lordchrist-quiz-s04-melchizedek-greater",
            now=now,
        )

    with pytest.raises(ValueError, match="future Series 05\\+ quiz release"):
        outcome_art.prove_provider_outcome_artifact(
            run_payload=run_payload,
            jobs_payload=jobs_payload,
            artifacts_payload=artifacts_payload,
            dispatch=_mk_dispatch(dispatch_release_id="lordchrist-quiz-series-04-v1"),
            source_run_id=run_id,
            source_run_attempt=attempt,
            requested_publication_id=pub_id,
            now=now,
        )

    with pytest.raises(ValueError, match="publication_id series differs from persisted dispatch release_id"):
        outcome_art.prove_provider_outcome_artifact(
            run_payload=run_payload,
            jobs_payload=jobs_payload,
            artifacts_payload=artifacts_payload,
            dispatch=_mk_dispatch(dispatch_pub_id="lordchrist-quiz-s06-chronography-354"),
            source_run_id=run_id,
            source_run_attempt=attempt,
            requested_publication_id="lordchrist-quiz-s06-chronography-354",
            now=now,
        )

    cross_dispatch = tmp_path / "cross-dispatch.json"
    cross_dispatch.write_text(
        _mk_dispatch(dispatch_pub_id="lordchrist-quiz-s06-chronography-354").model_dump_json(),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="publication_id series differs from persisted dispatch release_id"):
        outcome_art.main(
            [
                "validate",
                "--dispatch",
                str(cross_dispatch),
                "--outcome",
                str(recovered_path),
                "--publication-id",
                "lordchrist-quiz-s06-chronography-354",
            ]
        )


def test_future_quiz_e2e_reconcile_outcome_recovers_crashed_apply_without_provider(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Prove crashed Series 05 post-send state recovers via reconcile-outcome + apply-outcome."""
    import hashlib
    import io
    import zipfile

    import video_channel_manager.telegram_lordchrist_quiz_outcome_artifact as outcome_art
    from video_channel_manager.telegram_multichannel_outcome import GenericProviderOutcome
    from video_channel_manager.telegram_multichannel_state import GenericDispatchEnvelope

    _, release_path, state_checkout, release, ledger_path = _setup_isolated_quiz_env(monkeypatch, tmp_path)
    slot_time = datetime(2026, 12, 21, 10, 5, tzinfo=UTC)
    target_proof_path = tmp_path / "target-proof.json"
    target_proof_path.write_text(_target_proof(slot_time).model_dump_json(indent=2), encoding="utf-8")
    envelope_path = tmp_path / "dispatch.json"

    monkeypatch.setattr(
        "video_channel_manager.telegram_multichannel_cli.prepare_next",
        lambda *args, **kwargs: prepare_next(*args, **{**kwargs, "now": slot_time}),
    )

    run_id = "61234000077"
    attempt = "1"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "telegram_multichannel_cli",
            "prepare",
            "--profile",
            str(quiz.PROFILE_PATH),
            "--release",
            str(release_path),
            "--ledger",
            str(ledger_path),
            "--target-proof",
            str(target_proof_path),
            "--mode",
            "manual",
            "--publication-id",
            FIRST_SLOT_ID,
            "--run-id",
            run_id,
            "--run-attempt",
            attempt,
            "--github-sha",
            GITHUB_SHA,
            "--github-workflow-sha",
            WORKFLOW_SHA,
            "--envelope-output",
            str(envelope_path),
        ],
    )
    assert cli_main() == 0
    _commit_and_push_intent(state_checkout, release, run_id, attempt, envelope_path, target_proof_path)

    # Simulate archived outcome from failed run where apply-outcome crashed after upload-artifact.
    dispatch = GenericDispatchEnvelope.model_validate_json(envelope_path.read_text(encoding="utf-8"))
    archived_outcome = GenericProviderOutcome(
        schema_name="video-channel-manager.telegram-generic-provider-outcome",
        schema_version=1,
        publication_id=FIRST_SLOT_ID,
        provider_payload_sha256=dispatch.provider_payload_sha256,
        intent_id=dispatch.intent_id,
        provider_effect="verified",
        receipt=GenericSendReceipt(
            schema_name="video-channel-manager.telegram-generic-send-receipt",
            schema_version=1,
            project_key="lord-god-strength",
            publication_id=FIRST_SLOT_ID,
            provider_payload_sha256=dispatch.provider_payload_sha256,
            message_id=905777,
            message_url="https://t.me/lordchrist/905777",
            chat_id=-1001295216957,
            chat_username="lordchrist",
            verified_at_utc=slot_time,
        ),
    )
    outcome_bytes = (archived_outcome.model_dump_json(indent=2) + "\n").encode("utf-8")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(outcome_art.OUTCOME_FILENAME, outcome_bytes)
    archive_bytes = buf.getvalue()
    digest = "sha256:" + hashlib.sha256(archive_bytes).hexdigest()

    run_payload = {
        "run_attempt": 1,
        "head_branch": "main",
        "head_sha": GITHUB_SHA,
        "status": "completed",
        "conclusion": "failure",
        "path": f"{outcome_art.FUTURE_WORKFLOW_PATH}@main",
        "event": "workflow_dispatch",
    }
    jobs_payload = {
        "jobs": [
            {
                "steps": [
                    {"name": outcome_art.PERSIST_STEP, "conclusion": "success"},
                    {"name": outcome_art.SEND_STEP, "conclusion": "success"},
                    {"name": outcome_art.ARCHIVE_STEP, "conclusion": "success"},
                    {"name": outcome_art.FINAL_STATE_STEP, "conclusion": "failure"},
                ]
            }
        ]
    }
    artifacts_payload = {
        "artifacts": [
            {
                "id": 977,
                "name": outcome_art.artifact_name(run_id, attempt),
                "expired": False,
                "digest": digest,
                "size_in_bytes": len(archive_bytes),
                "workflow_run": {"id": int(run_id), "head_sha": GITHUB_SHA},
            }
        ]
    }

    def fake_json(url: str, *, token: str) -> dict[str, Any]:
        if "/jobs?" in url:
            return jobs_payload
        if "/artifacts?" in url:
            return artifacts_payload
        return run_payload

    monkeypatch.setattr(outcome_art, "_safe_github_json", fake_json)
    monkeypatch.setattr(outcome_art, "_safe_github_bytes", lambda url, *, token, max_bytes: archive_bytes)
    monkeypatch.setenv("GITHUB_REPOSITORY", "FedorMilovanov/video-channel-manager")
    monkeypatch.setenv("GH_TOKEN", "gh-token")

    persisted_dispatch = (
        state_checkout / f"content/telegram/lordchrist/quiz-series-dispatches/{run_id}-{attempt}/dispatch.json"
    )
    proof_path = tmp_path / "recovery-proof.json"
    recovered_outcome_path = tmp_path / "recovered-outcome.json"

    monkeypatch.setattr(
        sys,
        "argv",
        [
            "telegram_multichannel_cli",
            "verify-intent",
            "--release",
            str(release_path),
            "--ledger",
            str(ledger_path),
            "--envelope",
            str(persisted_dispatch),
        ],
    )
    assert cli_main() == 0
    assert (
        outcome_art.main(
            [
                "prove",
                "--dispatch",
                str(persisted_dispatch),
                "--source-run-id",
                run_id,
                "--source-run-attempt",
                attempt,
                "--publication-id",
                FIRST_SLOT_ID,
                "--proof-output",
                str(proof_path),
            ]
        )
        == 0
    )
    assert outcome_art.main(["fetch", "--proof", str(proof_path), "--outcome-output", str(recovered_outcome_path)]) == 0
    assert (
        outcome_art.main(
            [
                "validate",
                "--dispatch",
                str(persisted_dispatch),
                "--outcome",
                str(recovered_outcome_path),
                "--publication-id",
                FIRST_SLOT_ID,
            ]
        )
        == 0
    )
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "telegram_multichannel_cli",
            "apply-outcome",
            "--release",
            str(release_path),
            "--ledger",
            str(ledger_path),
            "--envelope",
            str(persisted_dispatch),
            "--outcome",
            str(recovered_outcome_path),
        ],
    )
    assert cli_main() == 0

    updated = load_ledger(ledger_path, release)
    assert updated.entries[FIRST_SLOT_ID].state == "published"
    assert updated.entries[FIRST_SLOT_ID].provider_effect == "verified"
    assert updated.entries[FIRST_SLOT_ID].message_id == 905777

    next_slot_time = datetime(2026, 12, 23, 10, 5, tzinfo=UTC)
    due_next = next_publication_freshness(release, updated, now=next_slot_time, max_lag_minutes=360)
    assert due_next.eligible is True
    assert due_next.publication_id == SECOND_SLOT_ID
