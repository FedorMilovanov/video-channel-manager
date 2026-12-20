from __future__ import annotations

import ast
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
import yaml

from scripts import lordchrist_quote_v6_publisher as publisher

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github/workflows/lordchrist-quote-v6-publisher.yml"


def test_write_unique_atomic_json_survives_stale_fixed_tmp_and_cleans_up_on_error(tmp_path: Path) -> None:
    target = tmp_path / "quote-batch-publication-ledger.json"
    target.write_text('{"old": true}\n', encoding="utf-8")
    # Simulate a crash leftover from the old fixed ".tmp" naming.
    stale_tmp = target.with_suffix(target.suffix + ".tmp")
    stale_tmp.write_text("partial crash artifact", encoding="utf-8")

    publisher._write_unique_atomic_json(target, '{"new": true}\n')
    assert target.read_text(encoding="utf-8") == '{"new": true}\n'
    assert stale_tmp.exists()
    assert list(tmp_path.glob(f".{target.name}.*.tmp")) == []

    # Simulate a write failure before replace; target stays intact and temp file is removed.
    with patch("os.fsync", side_effect=OSError("disk full")):
        with pytest.raises(OSError, match="disk full"):
            publisher._write_unique_atomic_json(target, '{"broken": true}\n')
    assert target.read_text(encoding="utf-8") == '{"new": true}\n'
    assert list(tmp_path.glob(f".{target.name}.*.tmp")) == []


def test_workflow_exposes_guarded_publish_batch_fallback_under_shared_lock() -> None:
    workflow = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    triggers = workflow.get("on", workflow.get(True))
    options = triggers["workflow_dispatch"]["inputs"]["action"]["options"]
    assert "publish-batch" in options

    job = workflow["jobs"]["quote-v6"]
    assert job["concurrency"]["group"] == "lordchrist-telegram-publisher"
    assert job["concurrency"]["cancel-in-progress"] is False

    steps = {step["name"]: step for step in job["steps"]}
    step = steps["Recheck and run one owner-dispatched reviewed batch card (in-window fallback)"]
    assert step["if"] == "github.event_name == 'workflow_dispatch' && inputs.action == 'publish-batch'"
    assert 'GITHUB_ACTOR" == "FedorMilovanov"' in step["run"]
    assert 'GITHUB_RUN_ATTEMPT" == "1"' in step["run"]
    assert 'BATCH_CONFIRM" == "PUBLISH-BATCH:$BATCH_PUBLICATION_ID"' in step["run"]
    assert "python -m scripts.lordchrist_quote_v6_publisher publish-batch" in step["run"]

    v6_step = steps["Determine exact v6 invocation"]
    assert "inputs.action != 'publish-batch'" in v6_step["if"]


def test_run_scheduled_batch_manual_fallback_validates_owner_and_confirmation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GITHUB_ACTOR", "someone-else")
    with pytest.raises(ValueError, match="owner-only"):
        publisher.run_scheduled_batch(
            tmp_path,
            github_get=lambda *a, **k: {},
            github_token="tok",
            manual_publication_id="lordchrist-christmas-a01",
            manual_confirm="PUBLISH-BATCH:lordchrist-christmas-a01",
        )

    monkeypatch.setenv("GITHUB_ACTOR", "FedorMilovanov")
    with pytest.raises(ValueError, match="confirmation mismatch"):
        publisher.run_scheduled_batch(
            tmp_path,
            github_get=lambda *a, **k: {},
            github_token="tok",
            manual_publication_id="lordchrist-christmas-a01",
            manual_confirm="PUBLISH:lordchrist-christmas-a01",
        )

    with pytest.raises(ValueError, match="valid publication_id"):
        publisher.run_scheduled_batch(
            tmp_path,
            github_get=lambda *a, **k: {},
            github_token="tok",
            manual_publication_id="bad id",
            manual_confirm="PUBLISH-BATCH:bad id",
        )


def test_send_committed_batch_manual_owner_trigger_checks_event_and_actor(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_envelope = SimpleNamespace(dispatch_mode="scheduled", scheduled_slot="evening")
    with (
        patch.object(publisher, "_validate_batch_intent", return_value=(None, None, fake_envelope)),
    ):
        monkeypatch.setenv("GITHUB_EVENT_NAME", "schedule")
        monkeypatch.setenv("GITHUB_ACTOR", "FedorMilovanov")
        with pytest.raises(ValueError, match="workflow_dispatch provenance"):
            publisher._send_committed_batch(
                tmp_path,
                None,  # type: ignore[arg-type]
                None,  # type: ignore[arg-type]
                fake_envelope,  # type: ignore[arg-type]
                calendar=None,  # type: ignore[arg-type]
                predecessor_queue=None,  # type: ignore[arg-type]
                predecessor_ledger=None,  # type: ignore[arg-type]
                predecessor_ledger_bytes=b"",
                item={},
                review_path="r",
                review_bytes=b"",
                github_get=lambda *a, **k: {},
                github_token="tok",
                manual_owner_trigger=True,
            )

        monkeypatch.setenv("GITHUB_EVENT_NAME", "workflow_dispatch")
        monkeypatch.setenv("GITHUB_ACTOR", "intruder")
        with pytest.raises(ValueError, match="owner-only"):
            publisher._send_committed_batch(
                tmp_path,
                None,  # type: ignore[arg-type]
                None,  # type: ignore[arg-type]
                fake_envelope,  # type: ignore[arg-type]
                calendar=None,  # type: ignore[arg-type]
                predecessor_queue=None,  # type: ignore[arg-type]
                predecessor_ledger=None,  # type: ignore[arg-type]
                predecessor_ledger_bytes=b"",
                item={},
                review_path="r",
                review_bytes=b"",
                github_get=lambda *a, **k: {},
                github_token="tok",
                manual_owner_trigger=True,
            )


@pytest.mark.parametrize(
    "relative_path",
    [
        "scripts/lord_god_article_wave_v3/mutations.py",
        "scripts/run_vk_wall_wave.py",
        "scripts/schedule_lord_god_article_wave.py",
        "scripts/schedule_lord_god_article_wave_current.py",
    ],
)
def test_one_shot_scripts_explicitly_disable_httpx_trust_env(relative_path: str) -> None:
    tree = ast.parse((ROOT / relative_path).read_text(encoding="utf-8"), filename=relative_path)
    calls = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id == "httpx"
        and node.func.attr == "Client"
    ]
    assert calls, f"expected httpx.Client call in {relative_path}"
    for call in calls:
        trust_env = {kw.arg: kw.value for kw in call.keywords}.get("trust_env")
        assert isinstance(trust_env, ast.Constant) and trust_env.value is False, (
            f"{relative_path}:{call.lineno} must pass trust_env=False"
        )
