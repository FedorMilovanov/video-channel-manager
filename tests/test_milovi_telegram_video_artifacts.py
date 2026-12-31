from __future__ import annotations

import copy
import hashlib
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from video_channel_manager import milovi_telegram_video_artifacts as mtva
from video_channel_manager.milovi_telegram_video_artifacts import conversion_argv


ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "milovi-telegram-video-artifacts.yml"
SOURCE_PROBE_WORKFLOW = ROOT / ".github" / "workflows" / "milovi-telegram-video-source-probe.yml"
CONTRACT = ROOT / "content" / "telegram" / "milovi-cake" / "video-conversion-contract-2026-08.json"


def test_silent_conversion_command_is_native_mp4_provider_free_and_no_upscale() -> None:
    argv = conversion_argv(Path("source.webm"), Path("milovi-v01.mp4"), source_has_audio=False)
    command = " ".join(argv)

    assert argv[0] == "ffmpeg"
    assert "-c:v libx264" in command
    assert "-pix_fmt yuv420p" in command
    assert "-movflags +faststart" in command
    assert "-fps_mode passthrough" in command
    assert "scale=trunc(iw/2)*2:trunc(ih/2)*2" in command
    assert "-an" in argv
    assert "-map 0:a:0" not in command
    assert "-threads 1" in command
    assert "-y" not in argv


def test_reviewed_source_audio_is_preserved_as_one_aac_stream() -> None:
    argv = conversion_argv(Path("source.webm"), Path("milovi-v01.mp4"), source_has_audio=True)
    command = " ".join(argv)

    assert "-map 0:v:0" in command
    assert "-map 0:a:0" in command
    assert "-an" not in argv
    assert "-c:a aac" in command
    assert "-b:a 128k" in command
    assert "-ar 48000" in command
    assert "-ac 2" in command
    assert "-map_metadata -1" in command
    assert "-map_chapters -1" in command


def test_conversion_execution_gate_is_explicit_provider_free_and_audio_reviewed() -> None:
    contract = json.loads(CONTRACT.read_text(encoding="utf-8"))
    review = contract["source_audio_review"]
    audio = contract["output_policy"]["audio_policy"]

    assert contract["conversion_execution_ready"] is True
    assert contract["provider_write_authorized"] is False
    assert contract["source_mutation_allowed"] is False
    assert contract["document_fallback_allowed"] is False
    assert review["status"] == "exact_probe_reviewed_for_transport_preservation"
    assert review["workflow_run_id"] == 32301057940
    assert review["artifact_id"] == 9383216524
    assert review["reviewed_video_count"] == 16
    assert review["required_audio_stream_count_per_source"] == 1
    assert review["required_source_audio_codec"] == "opus"
    assert review["required_source_audio_sample_rate_hz"] == 48000
    assert review["required_source_audio_channels"] == 2
    assert audio["source_audio_codec_reviewed"] == "opus"
    assert audio["output_audio_codec"] == "aac"
    assert audio["audio_bitrate_target"] == "128k"
    assert audio["sample_rate_hz"] == 48000
    assert audio["channels"] == 2
    assert audio["extra_audio_streams_allowed"] is False


def test_video_artifact_workflow_has_read_only_pr_proof_and_no_provider_writer_path() -> None:
    text = WORKFLOW.read_text(encoding="utf-8")
    trigger = text.split("permissions:", 1)[0]

    assert "workflow_dispatch:" in trigger
    assert "pull_request:" in trigger
    assert "push:" in trigger
    assert "branches: [main]" in trigger
    assert "permissions:\n  contents: read" in text
    assert "prove-provider-free-artifacts:" in text
    assert "permissions:\n      contents: read" in text
    # Neither job needs to write: the artifact build proves the accepted bytes and stores
    # them as a build artifact, so repository write access would be unused authority.
    assert "permissions:\n      contents: write" not in text
    assert "pull-requests: write" not in text
    assert "conversion_execution_ready" in text
    assert "provider_write_authorized" in text
    assert "source_mutation_allowed" in text
    assert "TELEGRAM_BOT_TOKEN" not in text
    assert "send-once" not in text
    assert "telegram_multichannel_cli" not in text
    assert "provider_access_performed" in text
    assert "provider_write_performed" in text
    assert "state/milovi-cake-telegram" not in text
    assert "[skip ci]" not in text.casefold()


def test_video_artifact_workflow_hardens_exact_head_and_runner_without_weakening_main() -> None:
    text = WORKFLOW.read_text(encoding="utf-8")

    assert "group: milovi-telegram-video-artifacts-${{ github.event_name }}-${{ github.ref }}" in text
    assert "cancel-in-progress: ${{ github.event_name == 'pull_request' }}" in text
    assert text.count("timeout-minutes: 45") == 2
    assert "ref: ${{ github.event.pull_request.head.sha }}" in text
    assert "milovi-telegram-video-pr-proof-${{ github.event.pull_request.head.sha }}" in text
    assert text.count("https://archive.ubuntu.com/ubuntu/") == 2
    assert text.count('Acquire::Retries "3";') == 2
    assert text.count('Acquire::http::Timeout "20";') == 2
    assert text.count('Acquire::https::Timeout "20";') == 2
    assert "if: github.event_name != 'pull_request' && github.ref == 'refs/heads/main'" in text


def test_video_artifact_workflow_installs_exact_toolchain_and_preserves_main_no_overwrite() -> None:
    text = WORKFLOW.read_text(encoding="utf-8")

    assert "c4eb3bf6ed6fd5c3c9e4c2d857e53d8bae093370" in text
    assert "repository: FedorMilovanov/Milovi_Cake" in text
    assert text.count("sudo apt-get install -y --no-install-recommends ffmpeg") == 2
    assert "ffmpeg -version | head -n 1" in text
    assert "ffprobe -version | head -n 1" in text
    assert "main advanced before Milovi video artifact build" in text
    assert "main advanced during Milovi video artifact build" in text
    # "No overwrite" is now structural: the workflow holds `contents: read`, delegates the
    # proof to a tested module, and fails on any difference.
    assert "contents: read" in text
    assert "git push" not in text
    assert text.count("python -m video_channel_manager.milovi_telegram_video_proof") == 2
    assert '--github-output "$GITHUB_OUTPUT"' in text

    proof = (ROOT / "src" / "video_channel_manager" / "milovi_telegram_video_proof.py").read_text(encoding="utf-8")
    assert '"hash-object"' in proof
    # The proof never publishes: the only thing it does with a difference is refuse and report.
    assert "nothing may be published from this workspace" in proof
    assert 'reservoir.get("artifact_commit")' in proof


def test_source_probe_workflow_proves_all_16_without_repository_or_provider_write() -> None:
    text = SOURCE_PROBE_WORKFLOW.read_text(encoding="utf-8")

    assert "permissions:\n  contents: read" in text
    assert "repository: FedorMilovanov/Milovi_Cake" in text
    assert "c4eb3bf6ed6fd5c3c9e4c2d857e53d8bae093370" in text
    assert "Probe all 16 exact sources without conversion" in text
    assert '"audio_stream_count": len(audios)' in text
    assert '"audio_codecs": [stream.get("codec_name") for stream in audios]' in text
    assert "provider_access_performed" in text
    assert "provider_write_performed" in text
    assert "git push" not in text
    assert "TELEGRAM_BOT_TOKEN" not in text


def test_source_probe_workflow_hardens_exact_head_and_cancels_only_stale_pr_probe() -> None:
    text = SOURCE_PROBE_WORKFLOW.read_text(encoding="utf-8")

    assert "group: milovi-telegram-video-source-probe-${{ github.event_name }}-${{ github.ref }}" in text
    assert "cancel-in-progress: ${{ github.event_name == 'pull_request' }}" in text
    assert "timeout-minutes: 30" in text
    assert "ref: ${{ github.event.pull_request.head.sha }}" in text
    assert "milovi-telegram-video-source-probes-${{ github.event.pull_request.head.sha || github.sha }}" in text
    assert text.count("https://archive.ubuntu.com/ubuntu/") == 1
    assert text.count('Acquire::Retries "3";') == 1
    assert text.count('Acquire::http::Timeout "20";') == 1
    assert text.count('Acquire::https::Timeout "20";') == 1


def _raw_probe(
    *,
    format_name: str = "matroska,webm",
    video_codec: str = "vp9",
    pix_fmt: str = "yuv420p",
    width: int = 720,
    height: int = 1280,
    avg_frame_rate: str = "30/1",
    duration: str = "12.5",
    audio_codec: str | None = "opus",
    sample_rate: str = "48000",
    channels: int = 2,
) -> dict[str, Any]:
    streams: list[dict[str, Any]] = [
        {
            "codec_type": "video",
            "codec_name": video_codec,
            "pix_fmt": pix_fmt,
            "width": width,
            "height": height,
            "avg_frame_rate": avg_frame_rate,
            "duration": duration,
        }
    ]
    if audio_codec is not None:
        streams.append(
            {
                "codec_type": "audio",
                "codec_name": audio_codec,
                "sample_rate": sample_rate,
                "channels": channels,
            }
        )
    return {"format": {"format_name": format_name, "duration": duration}, "streams": streams}


def test_probe_normalization_and_output_validation_fail_closed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    bad_json = tmp_path / "list.json"
    bad_json.write_text("[]", encoding="utf-8")
    with pytest.raises(ValueError, match="expected JSON object"):
        mtva._json(bad_json)

    monkeypatch.setattr(mtva.shutil, "which", lambda _tool: None)
    with pytest.raises(ValueError, match="required tool not found"):
        mtva._executable_sha256("ffmpeg")

    dummy_bin = tmp_path / "fake-tool"
    dummy_bin.write_bytes(b"fake-binary")
    monkeypatch.setattr(mtva.shutil, "which", lambda _tool: str(dummy_bin))
    env_rec = mtva._environment_record("ffmpeg 6.1", "ffprobe 6.1")
    assert env_rec["execution_environment_digest"].startswith("sha256:")

    monkeypatch.setattr(mtva, "_run", lambda argv, cwd=None: "[]")
    with pytest.raises(ValueError, match="non-object"):
        mtva._probe(dummy_bin)

    with pytest.raises(ValueError, match="streams are missing"):
        mtva._stream_list({}, "video")
    with pytest.raises(ValueError, match="positive media duration"):
        mtva._duration({"format": {"duration": "N/A"}}, {"duration": None})
    assert mtva._duration({"format": {"duration": "4.0"}}, {"duration": "N/A"}) == 4.0
    with pytest.raises(ValueError, match="positive average frame rate"):
        mtva._rate("0/0")
    with pytest.raises(ValueError, match="positive average frame rate"):
        mtva._rate("-1/1")
    with pytest.raises(ValueError, match="positive width"):
        mtva._positive_int(0, "width")

    with pytest.raises(ValueError, match="exactly one video stream"):
        mtva._normalized_probe({"format": {}, "streams": []})
    with pytest.raises(ValueError, match="at most one audio stream"):
        mtva._normalized_probe(
            {
                "format": {},
                "streams": [
                    {"codec_type": "video", "width": 720, "height": 1280, "avg_frame_rate": "30/1", "duration": "5"},
                    {"codec_type": "audio"},
                    {"codec_type": "audio"},
                ],
            }
        )
    with pytest.raises(ValueError, match="format object is missing"):
        mtva._normalized_probe(
            {
                "format": "bad",
                "streams": [
                    {"codec_type": "video", "width": 720, "height": 1280, "avg_frame_rate": "30/1", "duration": "5"}
                ],
            }
        )

    source_norm = mtva._normalized_probe(_raw_probe())
    mtva._validate_reviewed_source_audio("v01", source_norm)

    for patch_field, patch_val, err in [
        ("audio_stream_count", 0, "exactly one reviewed source audio stream"),
        ("audio_codec", "aac", "reviewed Opus contract"),
        ("audio_sample_rate_hz", 44100, "reviewed 48 kHz contract"),
        ("audio_channels", 1, "reviewed stereo contract"),
    ]:
        broken = {**source_norm, patch_field: patch_val}
        with pytest.raises(ValueError, match=err):
            mtva._validate_reviewed_source_audio("v01", broken)

    out_file = tmp_path / "out.mp4"
    out_file.write_bytes(b"mp4-bytes")
    out_norm = mtva._normalized_probe(_raw_probe(format_name="mov,mp4,m4a", video_codec="h264", audio_codec="aac"))
    mtva._validate_output(source_norm, out_norm, out_file)

    for overrides, err in [
        ({"container": "matroska"}, "container is not MP4"),
        ({"video_codec": "vp9"}, "video codec is not H.264"),
        ({"pixel_format": "yuv444p"}, "pixel format is not yuv420p"),
        ({"width": 719}, "dimensions must be even"),
        ({"width": 722}, "geometry must never upscale"),
        ({"width": 600}, "aspect ratio materially diverges"),
        ({"avg_frame_rate": "24/1"}, "average frame rate materially diverges"),
        ({"duration_seconds": 9.0}, "duration materially diverges"),
        ({"audio_stream_count": 0, "audio_present": False}, "remain exactly one output stream"),
        ({"audio_codec": "opus"}, "audio codec is not AAC"),
        ({"audio_sample_rate_hz": 44100}, "sample rate does not preserve"),
        ({"audio_channels": 1}, "channel count does not preserve"),
    ]:
        with pytest.raises(ValueError, match=err):
            mtva._validate_output(source_norm, {**out_norm, **overrides}, out_file)

    silent_source = mtva._normalized_probe(_raw_probe(audio_codec=None))
    silent_output = mtva._normalized_probe(_raw_probe(format_name="mov,mp4", video_codec="h264", audio_codec=None))
    mtva._validate_output(silent_source, silent_output, out_file)
    with pytest.raises(ValueError, match="silent-source acceptance must not introduce audio"):
        mtva._validate_output(silent_source, out_norm, out_file)

    empty_out = tmp_path / "empty.mp4"
    empty_out.write_bytes(b"")
    with pytest.raises(ValueError, match="outside reviewed Telegram native-video bounds"):
        mtva._validate_output(source_norm, out_norm, empty_out)


def test_contract_validation_and_build_all_cli_offline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    base_contract = json.loads(CONTRACT.read_text(encoding="utf-8"))
    mtva._validate_contract(base_contract)

    mutants: list[tuple[Any, str]] = [
        (lambda c: c.__setitem__("provider_write_authorized", True), "provider-inert"),
        (lambda c: c.__setitem__("document_fallback_allowed", True), "document fallback"),
        (lambda c: c.__setitem__("source_audio_review", None), "source audio review is missing"),
        (lambda c: c["source_audio_review"].__setitem__("status", "draft"), "not accepted for transport"),
        (lambda c: c["source_audio_review"].__setitem__("reviewed_video_count", 15), "source audio review mismatch"),
        (lambda c: c.__setitem__("output_policy", None), "video output policy is missing"),
        (lambda c: c["output_policy"].__setitem__("audio_policy", None), "audio output policy is missing"),
        (
            lambda c: c["output_policy"]["audio_policy"].__setitem__("source_audio_codec_reviewed", "aac"),
            "reviewed source audio codec",
        ),
        (lambda c: c["output_policy"]["audio_policy"].__setitem__("output_audio_codec", "opus"), "output audio codec"),
        (lambda c: c["output_policy"]["audio_policy"].__setitem__("audio_bitrate_target", "64k"), "audio bitrate"),
        (lambda c: c["output_policy"]["audio_policy"].__setitem__("sample_rate_hz", 24000), "audio sample rate"),
        (lambda c: c["output_policy"]["audio_policy"].__setitem__("channels", 1), "audio channels"),
        (
            lambda c: c["output_policy"]["audio_policy"].__setitem__("extra_audio_streams_allowed", True),
            "forbid extra audio",
        ),
        (lambda c: c["output_policy"].__setitem__("size_policy", {}), "hard-size limit"),
        (lambda c: c["output_policy"].__setitem__("overwrite_existing_output", True), "forbid output overwrite"),
    ]
    for mutate, err in mutants:
        candidate = copy.deepcopy(base_contract)
        mutate(candidate)
        with pytest.raises(ValueError, match=err):
            mtva._validate_contract(candidate)

    # Synthetic provider-free end-to-end build_all + CLI main() run across all 16 manifest items.
    manifest = json.loads((ROOT / mtva.SOURCE_MANIFEST).read_text(encoding="utf-8"))
    source_checkout = tmp_path / "milovi-src"
    blob_by_path: dict[str, str] = {}
    for item in manifest["videos"]:
        rel = Path(item["source_path"])
        full = source_checkout / rel
        full.parent.mkdir(parents=True, exist_ok=True)
        payload = (item["id"].encode("ascii") * 16)[:32]
        full.write_bytes(payload)
        blob_by_path[str(full)] = item["source_git_blob_sha1"]

    real_stat = Path.stat
    expected_sizes = {
        str(source_checkout / item["source_path"]): int(item["source_byte_size"]) for item in manifest["videos"]
    }

    class _FakeStat:
        def __init__(self, orig: Any, size: int) -> None:
            self._orig = orig
            self.st_size = size

        def __getattr__(self, name: str) -> Any:
            return getattr(self._orig, name)

    def fake_stat(self: Path, *args: Any, **kwargs: Any) -> Any:
        orig = real_stat(self, *args, **kwargs)
        key = str(self)
        if key in expected_sizes:
            return _FakeStat(orig, expected_sizes[key])
        return orig

    monkeypatch.setattr(Path, "stat", fake_stat)

    dummy_tool = tmp_path / "fake-ffmpeg"
    dummy_tool.write_bytes(b"ffmpeg-bin")
    monkeypatch.setattr(mtva.shutil, "which", lambda _tool: str(dummy_tool))

    def fake_run(argv: list[str], *, cwd: Path | None = None) -> str:
        if argv[:2] == ["git", "rev-parse"]:
            return str(manifest["source_commit"])
        if argv[:2] == ["git", "hash-object"]:
            return blob_by_path[argv[-1]]
        if argv[0] in ("ffmpeg", "ffprobe") and argv[1] == "-version":
            return f"{argv[0]} version 6.1.1-synthetic"
        if argv[0] == "ffprobe":
            target = argv[-1]
            if target.endswith(".webm"):
                return json.dumps(_raw_probe())
            return json.dumps(_raw_probe(format_name="mov,mp4,m4a", video_codec="h264", audio_codec="aac"))
        raise AssertionError(f"unexpected _run call: {argv}")

    def fake_subprocess_run(
        argv: list[str], check: bool = False, timeout: int | None = None
    ) -> subprocess.CompletedProcess[str]:
        assert argv[0] == "ffmpeg" and check is True and timeout == 600
        out_mp4 = Path(argv[-1])
        out_mp4.write_bytes(b"synthetic-mp4-" + out_mp4.name.encode("ascii"))
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(mtva, "_run", fake_run)
    monkeypatch.setattr(mtva.subprocess, "run", fake_subprocess_run)

    out_dir = tmp_path / "video-out"
    evidence_file = tmp_path / "evidence" / "conversion.json"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "milovi_telegram_video_artifacts",
            "--source-checkout",
            str(source_checkout),
            "--output-dir",
            str(out_dir),
            "--evidence",
            str(evidence_file),
        ],
    )
    assert mtva.main() == 0
    cli_summary = json.loads(capsys.readouterr().out)
    assert cli_summary["status"] == "accepted_16_of_16"
    assert cli_summary["accepted_output_count"] == 16
    assert cli_summary["provider_access_performed"] is False
    assert cli_summary["provider_write_performed"] is False
    assert hashlib.sha256(evidence_file.read_bytes()).hexdigest()

    # Re-running against populated output_dir refuses to overwrite existing outputs.
    with pytest.raises(ValueError, match="refusing to overwrite existing output"):
        mtva.build_all(source_checkout=source_checkout, output_dir=out_dir, evidence_path=evidence_file)


def test_milovi_video_artifacts_run_enforces_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    import subprocess

    def _timeout(*_a: object, **kw: object) -> object:
        assert kw.get("timeout") == 60
        raise subprocess.TimeoutExpired(["git"], 60)

    monkeypatch.setattr(mtva.subprocess, "run", _timeout)
    with pytest.raises(ValueError, match="timed out"):
        mtva._run(["git", "status"])
