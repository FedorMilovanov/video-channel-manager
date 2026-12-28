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
