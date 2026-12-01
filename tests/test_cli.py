from types import SimpleNamespace

import pytest
from typer.testing import CliRunner

import video_channel_manager.cli.app as cli_module

from video_channel_manager import __version__
from video_channel_manager.cli.app import app

runner = CliRunner()


def test_version_command() -> None:
    result = runner.invoke(app, ["version"])
    assert result.exit_code == 0
    assert __version__ in result.stdout


def test_schema_export(tmp_path) -> None:
    result = runner.invoke(app, ["schema", "export", "--output-dir", str(tmp_path)])
    assert result.exit_code == 0
    assert (tmp_path / "audit-package-v1.schema.json").exists()
    assert (tmp_path / "change-plan-v1.schema.json").exists()


@pytest.mark.parametrize("fail", [False, True])
def test_db_init_closes_database_on_success_and_failure(monkeypatch, fail: bool) -> None:
    calls: list[str] = []

    class FakeDatabase:
        def __init__(self, url: str) -> None:
            assert url == "sqlite:///:memory:"

        def create_schema(self) -> None:
            calls.append("create")
            if fail:
                raise RuntimeError("schema failed")

        def close(self) -> None:
            calls.append("close")

    monkeypatch.setattr(cli_module, "Database", FakeDatabase)
    monkeypatch.setattr(
        cli_module,
        "get_settings",
        lambda: SimpleNamespace(database_url="sqlite:///:memory:", ensure_runtime_directories=lambda: None),
    )
    if fail:
        with pytest.raises(RuntimeError, match="schema failed"):
            cli_module.db_init()
    else:
        cli_module.db_init()
    assert calls == ["create", "close"]


def test_doctor_example_export_plan_and_local_scan_commands(tmp_path, monkeypatch) -> None:
    from video_channel_manager.config import AppSettings

    fake_settings = AppSettings(
        data_dir=tmp_path / "data",
        database_url="sqlite:///:memory:",
        youtube_client_secret_file=tmp_path / "missing-secret.json",
        safe_mode=True,
        allow_destructive_operations=False,
    )
    monkeypatch.setattr(cli_module, "get_settings", lambda: fake_settings)

    doc_res = runner.invoke(app, ["doctor"])
    assert doc_res.exit_code == 0, doc_res.output
    assert "Video Channel Manager doctor" in doc_res.output

    ex_dir = tmp_path / "examples"
    ex_res = runner.invoke(app, ["example", "export", "--output-dir", str(ex_dir)])
    assert ex_res.exit_code == 0, ex_res.output
    plan_file = ex_dir / "change-plan.json"
    assert plan_file.is_file()

    val_ok = runner.invoke(app, ["plan", "validate", str(plan_file)])
    assert val_ok.exit_code == 0, val_ok.output
    assert "Plan is valid" in val_ok.output

    prev_ok = runner.invoke(app, ["plan", "preview", str(plan_file)])
    assert prev_ok.exit_code == 0, prev_ok.output
    assert "Add example video to author playlist" in prev_ok.output

    bad_plan = tmp_path / "bad-plan.json"
    bad_plan.write_text("{not-json", encoding="utf-8")
    assert runner.invoke(app, ["plan", "validate", str(bad_plan)]).exit_code == 2
    assert runner.invoke(app, ["plan", "preview", str(bad_plan)]).exit_code == 2

    # Destructive operation rejected when allow_destructive_operations=False.
    destructive_raw = cli_module.json.loads(plan_file.read_text(encoding="utf-8"))
    destructive_raw["operations"][0]["operation"] = "delete_video"
    destructive_raw["operations"][0]["risk"] = "destructive"
    destructive_file = tmp_path / "destructive-plan.json"
    destructive_file.write_text(cli_module.json.dumps(destructive_raw), encoding="utf-8")
    assert runner.invoke(app, ["plan", "validate", str(destructive_file)]).exit_code == 2

    # local scan: missing root -> exit 2; mocked scan -> exit 0
    assert runner.invoke(app, ["local", "scan", str(tmp_path / "nope")]).exit_code == 2
    monkeypatch.setattr(cli_module, "scan_local_media", lambda roots, *, include_hash: [])
    inv_out = tmp_path / "inv/local.json"
    scan_ok = runner.invoke(app, ["local", "scan", str(tmp_path), "--output", str(inv_out)])
    assert scan_ok.exit_code == 0, scan_ok.output
    assert inv_out.read_text(encoding="utf-8").strip() == "[]"
