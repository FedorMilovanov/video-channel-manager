from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS_DIR = ROOT / ".github/workflows"
WORKFLOW = WORKFLOWS_DIR / "lordchrist-telegram-poster.yml"
RECOVERY_WORKFLOW = WORKFLOWS_DIR / "lordchrist-reconcile-provider-outcome.yml"
APPROVAL_WORKFLOW = WORKFLOWS_DIR / "lordchrist-historical-editorial-approval.yml"
RICH_CANARY_WORKFLOW = WORKFLOWS_DIR / "lordchrist-rich-live-canary.yml"
RICH_CONTROLLER_WORKFLOW = WORKFLOWS_DIR / "lordchrist-rich-live-controller.yml"
RESEARCH_WORKFLOW = WORKFLOWS_DIR / "lordchrist-research-v2-publisher.yml"
WRITER_GROUP = "group: lordchrist-telegram-publisher"
QUIZ_WORKFLOW = WORKFLOWS_DIR / "lordchrist-quiz-series-04-poster.yml"
TELEGRAPH_WORKFLOW = WORKFLOWS_DIR / "lordchrist-telegraph-poster.yml"
QUOTE_V6_WORKFLOW = WORKFLOWS_DIR / "lordchrist-quote-v6-publisher.yml"
SHORTS4_WORKFLOW = WORKFLOWS_DIR / "lordchrist-shorts4-publisher.yml"
CHARNOCK_CORRECTION_WORKFLOW = WORKFLOWS_DIR / "lordchrist-charnock-corrections.yml"
CHARNOCK_SCHEDULE_WORKFLOW = WORKFLOWS_DIR / "lordchrist-charnock-scheduled-reissue.yml"
CHARNOCK_EDITORIAL_WORKFLOW = WORKFLOWS_DIR / "lordchrist-charnock-editorial-correction.yml"
HISTORICAL_CHRISTMAS_WORKFLOW = WORKFLOWS_DIR / "lordchrist-historical-christmas-poster.yml"
HISTORICAL_ARCHIVAL_SUCCESSOR_WORKFLOW = WORKFLOWS_DIR / "lordchrist-historical-archival-successor-poster.yml"
HISTORICAL_ARCHIVAL_SUCCESSOR_2_WORKFLOW = WORKFLOWS_DIR / "lordchrist-historical-archival-successor-2-poster.yml"
HISTORICAL_CHRISTMAS_SUCCESSOR_WORKFLOW = WORKFLOWS_DIR / "lordchrist-historical-christmas-successor-poster.yml"
HISTORICAL_CHRISTMAS_SUCCESSOR_2_WORKFLOW = WORKFLOWS_DIR / "lordchrist-historical-christmas-successor-2-poster.yml"
# HymnsForGod lane shares the protected state branch (state/lordchrist-telegram)
# and therefore the same serialized writer lock.
HYMNSFORGOD_WORKFLOW = WORKFLOWS_DIR / "hymnsforgod-scheduled-poster.yml"
HYMNSFORGOD_SN_WORKFLOW = WORKFLOWS_DIR / "hymnsforgod-silent-night-articles-poster.yml"
EXPECTED_LOCK_PARTICIPANTS = {
    WORKFLOW,
    RECOVERY_WORKFLOW,
    APPROVAL_WORKFLOW,
    QUIZ_WORKFLOW,
    TELEGRAPH_WORKFLOW,
    QUOTE_V6_WORKFLOW,
    SHORTS4_WORKFLOW,
    CHARNOCK_CORRECTION_WORKFLOW,
    CHARNOCK_SCHEDULE_WORKFLOW,
    CHARNOCK_EDITORIAL_WORKFLOW,
    HISTORICAL_CHRISTMAS_WORKFLOW,
    HISTORICAL_ARCHIVAL_SUCCESSOR_WORKFLOW,
    HISTORICAL_ARCHIVAL_SUCCESSOR_2_WORKFLOW,
    HISTORICAL_CHRISTMAS_SUCCESSOR_WORKFLOW,
    HISTORICAL_CHRISTMAS_SUCCESSOR_2_WORKFLOW,
    HYMNSFORGOD_WORKFLOW,
    HYMNSFORGOD_SN_WORKFLOW,
}


RETIRED_1525_WORKFLOWS = {
    "lordchrist-peasants1525-glossary-revision.yml",
    "lordchrist-peasants1525-reader-ux.yml",
    "lordchrist-peasants1525-rich-layout-repair.yml",
    "lordchrist-peasants1525-term-pages.yml",
}


def test_completed_1525_writers_are_archived_and_cannot_republish() -> None:
    archive = ROOT / ".github" / "retired-workflows"
    for name in RETIRED_1525_WORKFLOWS:
        assert not (WORKFLOWS_DIR / name).exists()
        assert (archive / name).is_file()


def workflow_text() -> str:
    return WORKFLOW.read_text(encoding="utf-8")


def test_complete_lordchrist_writer_surface_uses_lossless_serialization_contract() -> None:
    discovered = {path for path in WORKFLOWS_DIR.glob("*.yml") if WRITER_GROUP in path.read_text(encoding="utf-8")}

    assert not RESEARCH_WORKFLOW.exists()
    assert not RICH_CANARY_WORKFLOW.exists()
    assert not RICH_CONTROLLER_WORKFLOW.exists()
    assert discovered == EXPECTED_LOCK_PARTICIPANTS
    for path in discovered:
        text = path.read_text(encoding="utf-8")
        assert "cancel-in-progress: false" in text, path.name
        assert "queue: max" in text, path.name
        assert "queue: single" not in text, path.name
        assert "runs-on: ubuntu-24.04" in text, path.name
        assert "runs-on: ubuntu-latest" not in text, path.name

    approval = APPROVAL_WORKFLOW.read_text(encoding="utf-8")
    assert "telegram_historical_production approve-canary" in approval
    assert "LORDCHRIST_TELEGRAM_BOT_TOKEN" not in approval
    assert "telegram_historical_production preflight" not in approval
    assert "telegram_historical_production send" not in approval
    assert "sendRichMessage" not in approval


def test_lordchrist_scheduler_queues_pending_runs_without_cancelling_active_run() -> None:
    text = workflow_text()
    assert WRITER_GROUP in text
    assert "cancel-in-progress: false" in text
    assert "queue: max" in text
    assert "queue: single" not in text


def test_lordchrist_scheduler_retires_expired_windows_and_pins_runner() -> None:
    text = workflow_text()
    assert 'cron: "0 7 * * *"' not in text  # retired old quote-v4
    assert text.count('cron: "17 16 * * 1,3,6"') == 1  # archival successor lane (owner-approved 2026-12-26)
    assert 'cron: "0 18 * * 2,5,0"' not in text  # retired old quote-v4
    assert 'cron: "17 21 * * *"' not in text
    # These expressions are already the UTC form of the Moscow windows
    # (07:00 UTC = 10:00 Moscow, 18:00 UTC = 21:00 Moscow). A `timezone:` key
    # applies the offset a second time and stops publication:
    # tests/test_lordchrist_schedule_cron_contract.py proves both failure modes.
    assert "timezone: Europe/Moscow" not in text
    assert "runs-on: ubuntu-24.04" in text
    assert "runs-on: ubuntu-latest" not in text


def test_lordchrist_provider_paths_require_exact_current_main_ci_before_mutation() -> None:
    text = workflow_text()
    assert "actions: read" in text
    assert "Require current-main exact-SHA repository CI proof" in text
    assert "Re-prove current-main CI immediately before Telegram mutation" in text
    assert "Require exact current-main CI before historical state intent" in text
    assert text.count("telegram_github_quality_gate") == 4
    assert text.count("--workflow ci.yml") == 4
    assert text.count('--sha "$GITHUB_SHA"') == 4

    initial_quality = text.index("Require current-main exact-SHA repository CI proof")
    preflight = text.index("Read-only bot and channel preflight")
    persist = text.index("Persist intent and rendered payload before sendMessage")
    pre_send_quality = text.index("Re-prove current-main CI immediately before Telegram mutation")
    send = text.index("Send exactly one prepared message")
    assert initial_quality < preflight < persist < pre_send_quality < send

    historical_quality = text.index("Require exact current-main CI before historical state intent")
    historical_preflight = text.index("Read-only historical Telegram target proof")
    historical_persist = text.index("Persist historical intent before sendRichMessage")
    historical_send = text.index("Send exactly one historical rich message")
    assert historical_quality < historical_preflight < historical_persist < historical_send


def test_lordchrist_failed_final_ci_reproof_is_provider_free_and_durably_resolved() -> None:
    text = workflow_text()
    resolve = text.index("Resolve blocked pre-send intent as confirmed absent")
    send = text.index("Send exactly one prepared message")
    final_state = text.index("Persist exact Telegram result")
    assert resolve < send < final_state
    assert "steps.pre_send_quality.outcome != 'success'" in text
    assert "--resolution confirmed_absent" in text
    assert "failed before the Telegram send step" in text
    assert "steps.pre_send_quality.outcome == 'success'" in text


def test_lordchrist_archives_exact_provider_outcome_before_final_state_persistence() -> None:
    text = workflow_text()
    send = text.index("Send exactly one prepared message")
    capture = text.index("Capture exact Lordchrist provider outcome")
    archive = text.index("Archive exact Lordchrist provider outcome before state mutation")
    final_state = text.index("Persist exact Telegram result")
    assert send < capture < archive < final_state
    assert "telegram_lordchrist_outcome_cli" in text
    assert "lordchrist-provider-outcome-${{ github.run_id }}-${{ github.run_attempt }}" in text
    assert "path: .runtime/lordchrist-outcome.json" in text
    assert "if-no-files-found: error" in text
    assert "retention-days: 30" in text
    assert "include-hidden-files: true" in text


def test_completed_rich_live_surfaces_are_not_replayable_from_main() -> None:
    """The retired rich live-canary contour must stay unreachable, not merely undocumented.

    The previous version of this contract lived in `tests/test_lordchrist_rich_live_canary.py`
    behind `if not WORKFLOW_PATH.exists(): pytest.skip(...)`. Because the workflow is permanently
    absent by design, that test could never run: its single-writer and no-schedule assertions had
    never been evaluated. The retirement is now asserted where it holds — no workflow, no importer
    — and the canary module stays as tested history for the mutation register.
    """

    assert not RICH_CANARY_WORKFLOW.exists()
    assert not RICH_CONTROLLER_WORKFLOW.exists()

    writers = [
        path
        for path in WORKFLOWS_DIR.glob("*.yml")
        if "lordchrist_rich_live_canary" in path.read_text(encoding="utf-8")
    ]
    assert writers == []

    importers = [
        path.relative_to(ROOT).as_posix()
        for path in (ROOT / "src").rglob("*.py")
        if "lordchrist_rich_live_canary" in path.read_text(encoding="utf-8")
    ]
    assert importers == []
