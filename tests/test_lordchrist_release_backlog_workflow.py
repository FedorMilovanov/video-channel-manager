"""Read-only guarantees for the daily @lordchrist backlog report workflow."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github/workflows/lordchrist-release-backlog.yml"


def _source() -> str:
    return WORKFLOW.read_text(encoding="utf-8")


def test_read_only_and_scheduled() -> None:
    text = _source()
    assert "schedule:" in text
    assert "workflow_dispatch:" in text
    assert "contents: read" in text
    assert "contents: write" not in text
    assert "persist-credentials: false" in text
    for forbidden in ("secrets.", "sendMessage", "editPage", "createPage", "PUBLISH:"):
        assert forbidden not in text


def test_reports_from_the_real_queue_and_durable_ledger() -> None:
    text = _source()
    assert 'python -m venv "$runtime"' in text
    assert "-r requirements/telegram-publisher.txt" in text
    assert '"$runtime/bin/python" -m pip check' in text
    assert (
        'PYTHONPATH=src "$RUNNER_TEMP/lordchrist-backlog-runtime/bin/python" scripts/lordchrist_telegraph_backlog.py'
        in text
    )
    assert "--ledger-ref refs/remotes/origin/state/lordchrist-telegram" in text
    assert "--milovi-ledger-ref refs/remotes/origin/state/milovi-cake-telegram" in text
    assert "--svodka-ledger-ref refs/remotes/origin/state/svodka-telegram" in text
    assert "git fetch --depth=1 origin" in text
    assert (
        text.index("git fetch --depth=128 origin")
        < text.index("+refs/heads/state/lordchrist-telegram:")
        < text.index("git fetch --depth=1 origin")
    )
    assert "$GITHUB_STEP_SUMMARY" in text
    assert "::notice title=lordchrist-release-backlog::" in text
    assert "actions/upload-artifact@" in text


def test_quiz_run_evidence_is_bounded_read_only_and_degrades_explicitly():
    text = _source()
    assert "actions: read" in text and "actions: write" not in text
    assert "21 days ago" in text and "gh api --paginate" in text
    assert "event=schedule&branch=main" in text
    assert "Quiz run coverage unavailable" in text
    assert '--quiz-runs "$RUNNER_TEMP/quiz-runs.json"' in text
    assert "::warning title=lordchrist-release-backlog::" in text


def test_expired_v3_warning_survives_last_future_slot(tmp_path):
    import subprocess
    import yaml

    step = next(s for s in yaml.safe_load(_source())["jobs"]["report"]["steps"] if "--quiz-runs" in s.get("run", ""))
    tail = 'summary="$(head' + step["run"].split('summary="$(head', 1)[1]
    (tmp_path / "artifacts").mkdir()
    for summary, level in [
        ("calendar_at_risk_7d=0 | v3_expired_review=5", "warning"),
        ("calendar_at_risk_7d=1", "warning"),
        ("lifecycle_review=unknown", "warning"),
        ("lifecycle_review=12", "warning"),
        ("lifecycle_review=0", "notice"),
        ("calendar_at_risk_7d=0", "notice"),
    ]:
        (tmp_path / "artifacts/report.txt").write_text(summary + "\n", encoding="utf-8")
        out = subprocess.check_output(["bash", "-e", "-c", tail], cwd=tmp_path, text=True)
        assert out.startswith(f"::{level} title=lordchrist-release-backlog::")
