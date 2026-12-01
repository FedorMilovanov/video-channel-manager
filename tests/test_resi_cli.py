from __future__ import annotations

from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace

import pytest
from typer.testing import CliRunner

import video_channel_manager.cli.resi as resi_cli
from video_channel_manager.cli.app import app
from video_channel_manager.resi_handoff import ResiHandoffSpec

URL = "https://resi.media/GiHDtf/9aa9ac24-fb79-4ca9-95ef-a3253afdf63f/Manifest.mpd?src=emb"
PAGE_URL = "https://example.org/live"


def test_primary_cli_generates_bom_handoff_with_human_timestamps(tmp_path: Path) -> None:
    output = tmp_path / "resi-handoff.ps1"
    result = CliRunner().invoke(
        app,
        [
            "resi",
            "handoff",
            URL,
            "--start",
            "50:12",
            "--end",
            "1:49:52",
            "--output",
            str(output),
        ],
    )

    assert result.exit_code == 0, result.output
    assert output.is_file()
    assert output.read_bytes().startswith(b"\xef\xbb\xbf")
    script = output.read_text(encoding="utf-8-sig")
    assert "$Title = 'Resi 9aa9ac24-fb79-4ca9-95ef-a3253afdf63f'" in script
    assert "$TrimStart = '00:50:12'" in script
    assert "$TrimEnd = '01:49:52'" in script
    assert "$TrimDuration = '00:59:40'" in script
    assert "Provider effect: impossible" in result.output


def test_background_watch_helpers_and_single_audio_handoff_gate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cmd = resi_cli._background_watch_command(
        page_url=PAGE_URL,
        known_manifest=URL,
        compare_page="https://example.org/en",
        timeout_seconds=60,
        poll_seconds=5,
        probe_wait_seconds=2,
        max_consecutive_probe_errors=3,
        latest_txt=tmp_path / "latest.txt",
        capture_json=tmp_path / "capture.json",
        state=tmp_path / "state.json",
    )
    assert "--known-manifest" in cmd
    assert "--compare-page" in cmd

    with pytest.raises(RuntimeError, match="supported only on Windows"):
        resi_cli._start_background_watch(
            cmd,
            repository_root=tmp_path,
            log_path=tmp_path / "bg.log",
            pid_path=tmp_path / "bg.pid",
            platform_name="posix",
        )
    with pytest.raises(ValueError, match="cannot be negative"):
        resi_cli._start_background_watch(
            cmd,
            repository_root=tmp_path,
            log_path=tmp_path / "bg.log",
            pid_path=tmp_path / "bg.pid",
            platform_name="nt",
            startup_wait_seconds=-0.5,
        )

    pid_file = tmp_path / "bg.pid"
    pid_file.write_text("stale\n", encoding="utf-8")
    with pytest.raises(RuntimeError, match="exited during startup"):
        resi_cli._start_background_watch(
            cmd,
            repository_root=tmp_path,
            log_path=tmp_path / "bg.log",
            pid_path=pid_file,
            platform_name="nt",
            popen_factory=lambda *a, **kw: SimpleNamespace(pid=4321, poll=lambda: 2),
            sleeper=lambda _: None,
        )
    assert not pid_file.exists()

    pid = resi_cli._start_background_watch(
        cmd,
        repository_root=tmp_path,
        log_path=tmp_path / "bg.log",
        pid_path=pid_file,
        platform_name="nt",
        popen_factory=lambda *a, **kw: SimpleNamespace(pid=4321, poll=lambda: None),
        sleeper=lambda _: None,
    )
    assert pid == 4321
    assert pid_file.read_text(encoding="utf-8").strip() == "4321"

    spec = ResiHandoffSpec(source_url=URL)
    gated = resi_cli._render_handoff(spec, require_single_audio=True)
    assert "Verifying source has exactly one audio stream..." in gated

    monkeypatch.setattr(resi_cli, "render_powershell_handoff", lambda s: "# missing marker")
    with pytest.raises(RuntimeError, match="insertion point is missing"):
        resi_cli._render_handoff(spec, require_single_audio=True)


def test_resi_watch_sample_and_handoff_cli_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    runner = CliRunner()
    monkeypatch.setattr(resi_cli, "_repository_root", lambda: tmp_path)
    monkeypatch.setattr(resi_cli, "keep_system_awake", nullcontext)

    # 1. Foreground watch success + failure + KeyboardInterrupt
    monkeypatch.setattr(
        resi_cli,
        "watch_for_new_manifest",
        lambda *a, **kw: {"target": {"manifest_url": URL, "player_id": "player-1"}},
    )
    ok_watch = runner.invoke(app, ["resi", "watch", PAGE_URL])
    assert ok_watch.exit_code == 0, ok_watch.output
    assert "NEW RESI MANIFEST CAPTURED" in ok_watch.output
    assert "player-1" in ok_watch.output

    def fail_watch(*a: object, **kw: object) -> dict[str, object]:
        raise RuntimeError("probe exhausted")

    monkeypatch.setattr(resi_cli, "watch_for_new_manifest", fail_watch)
    bad_watch = runner.invoke(app, ["resi", "watch", PAGE_URL])
    assert bad_watch.exit_code == 2

    def interrupt_watch(*a: object, **kw: object) -> dict[str, object]:
        raise KeyboardInterrupt

    monkeypatch.setattr(resi_cli, "watch_for_new_manifest", interrupt_watch)
    stopped = runner.invoke(app, ["resi", "watch", PAGE_URL])
    assert stopped.exit_code == 130

    # 2. Background watch CLI success & failure
    monkeypatch.setattr(resi_cli, "_start_background_watch", lambda *a, **kw: 9876)
    bg_ok = runner.invoke(app, ["resi", "watch", PAGE_URL, "--background"])
    assert bg_ok.exit_code == 0
    assert "PID 9876" in bg_ok.output

    def fail_bg(*a: object, **kw: object) -> int:
        raise RuntimeError("unsupported platform")

    monkeypatch.setattr(resi_cli, "_start_background_watch", fail_bg)
    bg_fail = runner.invoke(app, ["resi", "watch", PAGE_URL, "--background"])
    assert bg_fail.exit_code == 2

    # 3. Sample CLI success & failure
    sample_file = tmp_path / "sample-01.m4a"
    sample_file.write_bytes(b"audio")
    monkeypatch.setattr(resi_cli, "create_audio_samples", lambda *a, **kw: [sample_file])
    smp_ok = runner.invoke(app, ["resi", "sample", URL])
    assert smp_ok.exit_code == 0
    assert "Language preflight samples ready" in smp_ok.output

    def fail_sample(*a: object, **kw: object) -> list[Path]:
        raise ValueError("multiple audio tracks")

    monkeypatch.setattr(resi_cli, "create_audio_samples", fail_sample)
    smp_bad = runner.invoke(app, ["resi", "sample", URL])
    assert smp_bad.exit_code == 2

    # 4. Handoff invalid encoder & default output path + --require-single-audio
    bad_handoff = runner.invoke(app, ["resi", "handoff", URL, "--encoder", "bogus"])
    assert bad_handoff.exit_code != 0

    default_handoff = runner.invoke(app, ["resi", "handoff", URL, "--require-single-audio"])
    assert default_handoff.exit_code == 0, default_handoff.output
    assert "Require single source audio before new FULL download: true" in default_handoff.output

    monkeypatch.setattr(resi_cli, "_render_handoff", lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("bad marker")))
    fail_render = runner.invoke(app, ["resi", "handoff", URL])
    assert fail_render.exit_code == 2
