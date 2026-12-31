from __future__ import annotations

import importlib.util
import json
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parents[1]
TOOL = ROOT / "scripts/rebuild_hymnsforgod_cycle_release.py"
CYCLE_DIRS = (
    ROOT / "content/telegram/hymnsforgod/cycle-2027-01-christmas",
    ROOT / "content/telegram/hymnsforgod/cycle-2027-01-redated",
)
WORKFLOW = ROOT / ".github/workflows/hymnsforgod-scheduled-poster.yml"


def load_tool():
    spec = importlib.util.spec_from_file_location("hymnsforgod_seal", TOOL)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_release_seal_rebuilds_exactly_from_its_post_sources() -> None:
    """The sealed release must be reproducible from the posts it names.

    This is the guard against hand-editing a published post: any text change without re-sealing
    makes this test fail, and so does any re-seal produced by a different code path than the one
    the transport uses.
    """
    assert load_tool().verify() == 0


def test_both_cycle_directories_carry_the_same_sealed_release() -> None:
    left = json.loads((CYCLE_DIRS[0] / "release-2027.json").read_text(encoding="utf-8"))
    right = json.loads((CYCLE_DIRS[1] / "release-2027.json").read_text(encoding="utf-8"))
    assert left == right


def test_authorized_release_matches_its_reviewed_candidate() -> None:
    tool = load_tool()
    for directory in CYCLE_DIRS:
        queue = tool.load_release(directory / "release-2027.json")
        assert queue.release_authorized is True
        assert queue.reviewed_candidate_sha256 == queue.candidate_digest()
        assert queue.reviewed_by


def test_poster_workflow_asserts_the_live_release_digest() -> None:
    tool = load_tool()
    queue = tool.load_release(CYCLE_DIRS[1] / "release-2027.json")
    declared = set(re.findall(r"RELEASE_DIGEST: (sha256:[0-9a-f]{64})", WORKFLOW.read_text(encoding="utf-8")))
    assert declared == {queue.digest}


def test_manifest_digests_track_the_release() -> None:
    tool = load_tool()
    for directory in CYCLE_DIRS:
        queue = tool.load_release(directory / "release-2027.json")
        manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
        assert manifest["release"]["digest"] == queue.digest
        assert manifest["release"]["candidate_digest"] == queue.candidate_digest()
        source_by_id = {item.publication_id: item.source_sha256 for item in queue.items}
        for entry in manifest["posts"]:
            assert entry["sha256"] == source_by_id[entry["publication_id"]], entry["publication_id"]


def test_january_review_is_an_unsigned_tail_not_a_replacement():
    import pytest
    from video_channel_manager.telegram_multichannel_state import initialize_ledger

    tool = load_tool()
    base = tool.load_release(tool.TAIL_REVIEW_DIR / "predecessor-2026-12-28.json")
    candidate = tool.build_tail_review()
    assert candidate.release_id != base.release_id
    assert not candidate.release_authorized
    assert candidate.reviewed_by is None and candidate.reviewed_candidate_sha256 is None
    with pytest.raises(ValueError, match="authorized"):
        initialize_ledger(candidate)
    assert len(candidate.items) == 3
    for new, old, count in zip(candidate.items, base.items[3:], (5, 3, 4), strict=True):
        assert (new.publication_id, new.scheduled_at) == (old.publication_id, old.scheduled_at)
        assert new.payload.media == old.payload.media
        assert new.payload.provider_payload_sha256 != old.payload.provider_payload_sha256
        html = new.payload.html_text
        originals = re.findall(r"<p><b>🕯 [IV]+</b><br><i>(.*?)</i>", old.payload.html_text)
        assert len(originals) == count
        assert [s for s in re.findall(r"<p><i>(.*?)</i></p>", html) if s in originals] == originals
        assert len(re.findall(r"<p><b>[IV]+ · ", html)) == count
        assert "━━" not in html and "📶" not in html
        assert html.count("<img ") == len(old.payload.media)
        assert html.count('<a href="https://') >= 2
        assert all(len(re.sub(r"<[^>]*>", "", line)) <= 360 for line in html.splitlines())
    town, angels, joy = [item.payload.expected_plain_text for item in candidate.items]
    assert "И собравшиеся превыше" not in town and "Эммануил" in town
    assert "десять строф" in angels and "три строфы" in angels
    assert "Псалом 97:8" in joy and "Псалом 98" in joy and "1387" not in joy
    assert base.digest == tool.PREDECESSOR_DIGEST
    live = tool.load_release(tool.LIVE_RELEASE)
    assert live.items[:3] == base.items[:3]
    assert candidate.candidate_digest() == "sha256:97cb0577d19c6456a0475cf46c26fd49174027d57f18b04dc282a2ad917bcd93"
    assert live.release_authorized and live.digest != base.digest
    for new, approved in zip(live.items[3:], candidate.items, strict=True):
        assert new.payload == approved.payload and new.scheduled_at == approved.scheduled_at


def test_january_review_cli_cannot_write_or_authorize(capsys, monkeypatch, tmp_path):
    import pytest

    tool = load_tool()
    assert tool.main(["--review-tail"]) == 0
    assert json.loads(capsys.readouterr().out)["release_authorized"] is False
    for flag in ["--write", "--verify", "--authorize"]:
        with pytest.raises(SystemExit) as exc:
            tool.main(["--review-tail", flag])
        assert exc.value.code == 2
    (tmp_path / "predecessor-2026-12-28.json").write_bytes(
        (tool.TAIL_REVIEW_DIR / "predecessor-2026-12-28.json").read_bytes()
    )
    monkeypatch.setattr(tool, "TAIL_REVIEW_DIR", tmp_path)
    with pytest.raises(ValueError, match="inventory"):
        tool.build_tail_review()
    monkeypatch.setattr(tool, "PREDECESSOR_DIGEST", "sha256:" + "0" * 64)
    with pytest.raises(ValueError, match="original"):
        tool.build_tail_review()
