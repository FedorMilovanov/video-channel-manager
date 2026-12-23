from __future__ import annotations

import json
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from video_channel_manager.youtube_stable_state import write_new_json
from video_channel_manager.youtube_upload_plan import UploadPlanError


def test_write_new_json_refuses_concurrent_overwrite(tmp_path, monkeypatch):
    target = tmp_path / "immutable.json"
    both_ready = threading.Barrier(2)
    original_exists = Path.exists
    original_link = os.link

    def synchronized_exists(path: Path) -> bool:
        if path == target:
            both_ready.wait(timeout=5)
            return False
        return original_exists(path)

    def synchronized_link(source, destination, *args, **kwargs):
        both_ready.wait(timeout=5)
        return original_link(source, destination, *args, **kwargs)

    monkeypatch.setattr(Path, "exists", synchronized_exists)
    monkeypatch.setattr(os, "link", synchronized_link)

    def write(label: str) -> str:
        try:
            write_new_json(target, {"writer": label})
        except UploadPlanError:
            return "rejected"
        return "written"

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(write, ("first", "second")))

    assert sorted(results) == ["rejected", "written"]
    assert json.loads(target.read_text(encoding="utf-8"))["writer"] in {"first", "second"}
    assert list(tmp_path.glob(".immutable.json.*.tmp")) == []


def test_write_new_json_preserves_existing_immutable_file(tmp_path):
    target = tmp_path / "immutable.json"
    target.write_text('{"original": true}\n', encoding="utf-8")

    with pytest.raises(UploadPlanError, match="Refusing to overwrite immutable evidence"):
        write_new_json(target, {"replacement": True})

    assert json.loads(target.read_text(encoding="utf-8")) == {"original": True}
    assert list(tmp_path.glob(".immutable.json.*.tmp")) == []
