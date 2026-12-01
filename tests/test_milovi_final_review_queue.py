from __future__ import annotations

from pathlib import Path

from video_channel_manager.platforms.vk import milovi_final_review_queue as review


def _candidate(youtube_id: str, gate: str = "MEDIA_RECONCILIATION_REQUIRED") -> dict[str, object]:
    return {
        "youtube_id": youtube_id,
        "title": youtube_id,
        "scope": "CAKE",
        "transfer_gate": gate,
    }


def test_manual_adjudication_scope_is_exact_and_conservative() -> None:
    assert len(review._MANUAL_ADJUDICATIONS) == 8
    decisions = [row["decision"] for row in review._MANUAL_ADJUDICATIONS.values()]
    assert decisions.count("EXISTING_NATIVE_REPRESENTATION_OBSERVED") == 5
    assert decisions.count("DISTINCT_FROM_PROBED_VK_CLIP") == 2
    assert decisions.count("REFERENCE_NATIVE_REPRESENTATION_OBSERVED") == 1


def test_candidate_derivation_blocks_five_existing_native_representations() -> None:
    resolved = [
        "FQGxV4DRPQw",
        "MdQ0kNBSsa8",
        "cE0ofu6WV3s",
        "CQ29P1F8Hfo",
        "R-LknUy9BEs",
    ]
    candidates = [_candidate(youtube_id) for youtube_id in resolved]
    candidates.extend([_candidate("safe-a"), _candidate("safe-b")])

    blocked, remaining = review._derive_candidate_rows(candidates)

    assert {row["youtube_id"] for row in blocked} == set(resolved)
    assert {row["youtube_id"] for row in remaining} == {"safe-a", "safe-b"}
    assert all(row["upload_authorized"] is False for row in blocked + remaining)


def test_negative_controls_never_become_existing_native_blocks() -> None:
    candidates = [_candidate("SiluLt5Bz1c"), _candidate("BAVKrQQ00XI")]
    blocked, remaining = review._derive_candidate_rows(candidates)

    assert blocked == []
    assert {row["youtube_id"] for row in remaining} == {"SiluLt5Bz1c", "BAVKrQQ00XI"}
    assert all(row["status"] == "NOT_PROVEN_MISSING_REVIEW_REQUIRED" for row in remaining)


def test_module_source_has_no_provider_mutation_primitives() -> None:
    source = Path(review.__file__).read_text(encoding="utf-8")

    assert '"provider_writes": 0' in source
    assert ".click(" not in source
    assert ".fill(" not in source
    assert "set_input_files" not in source
    assert "video.save" not in source
    assert "wall.post" not in source
    assert '"upload_authorized": False' in source


def _make_gap_zip(
    tmp_path: Path,
    *,
    name: str = "gap.zip",
    manifest_override: dict[str, object] | None = None,
    result_override: dict[str, object] | None = None,
    candidate_count: int = 25,
) -> tuple[Path, str]:
    import hashlib
    import json
    import zipfile

    from video_channel_manager.platforms.vk import milovi_gap_thumbnail_evidence as gap

    candidates: list[dict[str, object]] = [
        _candidate("FQGxV4DRPQw"),
        _candidate("MdQ0kNBSsa8"),
        _candidate("cE0ofu6WV3s"),
        _candidate("CQ29P1F8Hfo"),
        _candidate("R-LknUy9BEs"),
        _candidate("SiluLt5Bz1c", "IP_HOLD_DO_NOT_TRANSFER"),
        _candidate("BAVKrQQ00XI", "TRADEMARK_REVIEW_REQUIRED"),
    ]
    while len(candidates) < candidate_count:
        candidates.append(_candidate(f"cand-{len(candidates):02d}"))
    candidates = candidates[:candidate_count]

    result: dict[str, object] = {
        "schema": gap.OUTPUT_SCHEMA,
        "project_key": gap.MILOVI_PROJECT_KEY,
        "youtube_channel_id": gap.MILOVI_YOUTUBE_CHANNEL_ID,
        "community_id": gap.MILOVI_COMMUNITY_ID,
        "owner_id": gap.MILOVI_OWNER_ID,
        "read_only": True,
        "provider_writes": 0,
        "provider_mutation_authorized": False,
        "input_evidence": {
            "exact_public_ui_clip_count": 106,
            "exact_wall_native_clip_count": 106,
            "exact_ui_wall_intersection_count": 106,
            "ui_only_count": 0,
            "wall_only_count": 0,
            "surface_complete_claim": False,
        },
        "safety": {"upload_authorized": False},
        "candidates": candidates,
    }
    if result_override:
        result.update(result_override)
    result_raw = json.dumps(result, ensure_ascii=False).encode("utf-8")
    manifest: dict[str, object] = {
        "schema": f"{gap.OUTPUT_SCHEMA}-manifest",
        "result_sha256": hashlib.sha256(result_raw).hexdigest(),
    }
    if manifest_override:
        manifest.update(manifest_override)
    manifest_raw = json.dumps(manifest, ensure_ascii=False).encode("utf-8")

    zip_path = tmp_path / name
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("00-manifest.json", manifest_raw)
        archive.writestr("01-gap-thumbnail-reconciliation.json", result_raw)
    return zip_path, hashlib.sha256(zip_path.read_bytes()).hexdigest()


def _make_sequence_zip(
    tmp_path: Path,
    *,
    name: str = "seq.zip",
    manifest_override: dict[str, object] | None = None,
    result_override: dict[str, object] | None = None,
    omit_pair: bool = False,
) -> tuple[Path, str, str]:
    import hashlib
    import json
    import zipfile

    from video_channel_manager.platforms.vk import milovi_gap_thumbnail_evidence as gap
    from video_channel_manager.platforms.vk import milovi_video_sequence_evidence as sequence

    pair_results = [
        {
            "youtube_id": yt_id,
            "vk_remote_id": spec["vk_remote_id"],
            "evidence_class": "NO_TIMELINE_MATCH",
        }
        for yt_id, spec in review._MANUAL_ADJUDICATIONS.items()
    ]
    if omit_pair:
        pair_results.pop()

    result: dict[str, object] = {
        "schema": sequence.OUTPUT_SCHEMA,
        "status": "completed",
        "project_key": gap.MILOVI_PROJECT_KEY,
        "youtube_channel_id": gap.MILOVI_YOUTUBE_CHANNEL_ID,
        "community_id": gap.MILOVI_COMMUNITY_ID,
        "owner_id": gap.MILOVI_OWNER_ID,
        "read_only": True,
        "provider_writes": 0,
        "provider_mutation_authorized": False,
        "browser_probe": {"youtube_capture_count": 8, "vk_capture_count": 8},
        "safety": {"upload_authorized": False, "transfer_queue_created": False},
        "pair_results": pair_results,
    }
    if result_override:
        result.update(result_override)
    result_raw = json.dumps(result, ensure_ascii=False).encode("utf-8")
    result_sha = hashlib.sha256(result_raw).hexdigest()
    manifest: dict[str, object] = {
        "schema": f"{sequence.OUTPUT_SCHEMA}-manifest",
        "result_sha256": result_sha,
    }
    if manifest_override:
        manifest.update(manifest_override)
    manifest_raw = json.dumps(manifest, ensure_ascii=False).encode("utf-8")

    zip_path = tmp_path / name
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("00-manifest.json", manifest_raw)
        archive.writestr("01-video-sequence-reconciliation.json", result_raw)
    return zip_path, hashlib.sha256(zip_path.read_bytes()).hexdigest(), result_sha


def test_build_final_review_queue_bundle_and_cli_roundtrip(tmp_path: Path, monkeypatch, capsys) -> None:
    import json
    import sys
    import zipfile

    import pytest

    gap_zip, gap_sha = _make_gap_zip(tmp_path)
    seq_zip, seq_sha, seq_res_sha = _make_sequence_zip(tmp_path)

    with pytest.raises(ValueError, match="unexpected gap evidence SHA-256"):
        review.build_final_review_queue(gap_input=gap_zip, sequence_input=seq_zip)

    monkeypatch.setattr(review, "ACCEPTED_GAP_ZIP_SHA256", gap_sha)
    with pytest.raises(ValueError, match="unexpected exact-VK sequence evidence SHA-256"):
        review.build_final_review_queue(gap_input=gap_zip, sequence_input=seq_zip)

    monkeypatch.setattr(review, "ACCEPTED_SEQUENCE_ZIP_SHA256", seq_sha)
    monkeypatch.setattr(review, "ACCEPTED_SEQUENCE_RESULT_SHA256", seq_res_sha)

    out_dir = tmp_path / "bundle"
    out_zip = tmp_path / "bundle.zip"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "milovi_final_review_queue",
            "--gap-input",
            str(gap_zip),
            "--sequence-input",
            str(seq_zip),
            "--output-dir",
            str(out_dir),
            "--zip-output",
            str(out_zip),
        ],
    )
    assert review.main() == 0
    summary = json.loads(capsys.readouterr().out)
    assert summary["status"] == "completed_manual_sequence_adjudication"
    assert summary["blocked_existing"] == 5
    assert summary["remaining"] == 20
    assert summary["ip_hold"] == 1
    assert summary["trademark_review"] == 1
    assert summary["media_reconciliation"] == 18
    assert summary["provider_writes"] == 0
    assert out_zip.is_file()
    with zipfile.ZipFile(out_zip) as zf:
        assert sorted(zf.namelist()) == [
            "00-manifest.json",
            "01-final-review-queue.json",
            "02-final-review-queue.md",
        ]
        md = zf.read("02-final-review-queue.md").decode("utf-8")
        assert "Existing native representations — do not upload" in md

    # Re-running against an existing output_dir fails closed with exit code 2
    assert review.main() == 2
    err_payload = json.loads(capsys.readouterr().out)
    assert err_payload["status"] == "failed"
    assert err_payload["provider_writes"] == 0


def test_final_review_queue_validation_rejects_corrupt_inputs(tmp_path: Path, monkeypatch) -> None:
    import zipfile

    import pytest

    non_obj_zip = tmp_path / "list.zip"
    with zipfile.ZipFile(non_obj_zip, "w") as zf:
        zf.writestr("member.json", "[1, 2, 3]")
    with pytest.raises(ValueError, match="must contain a JSON object"):
        review._read_json_member(non_obj_zip, "member.json")

    bad_manifest_gap, sha = _make_gap_zip(tmp_path, name="g1.zip", manifest_override={"schema": "wrong"})
    monkeypatch.setattr(review, "ACCEPTED_GAP_ZIP_SHA256", sha)
    with pytest.raises(ValueError, match="unexpected gap manifest schema"):
        review._validate_gap_input(bad_manifest_gap)

    bad_res_gap, sha = _make_gap_zip(tmp_path, name="g2.zip", result_override={"schema": "wrong"})
    monkeypatch.setattr(review, "ACCEPTED_GAP_ZIP_SHA256", sha)
    with pytest.raises(ValueError, match="unexpected gap result schema"):
        review._validate_gap_input(bad_res_gap)

    bad_sha_gap, sha = _make_gap_zip(tmp_path, name="g3.zip", manifest_override={"result_sha256": "0" * 64})
    monkeypatch.setattr(review, "ACCEPTED_GAP_ZIP_SHA256", sha)
    with pytest.raises(ValueError, match="gap result SHA-256 does not match manifest"):
        review._validate_gap_input(bad_sha_gap)

    bad_contract_gap, sha = _make_gap_zip(tmp_path, name="g4.zip", result_override={"provider_writes": 1})
    monkeypatch.setattr(review, "ACCEPTED_GAP_ZIP_SHA256", sha)
    with pytest.raises(ValueError, match="gap evidence identity/read-only contract is invalid"):
        review._validate_gap_input(bad_contract_gap)

    bad_count_gap, sha = _make_gap_zip(tmp_path, name="g5.zip", candidate_count=24)
    monkeypatch.setattr(review, "ACCEPTED_GAP_ZIP_SHA256", sha)
    with pytest.raises(ValueError, match="expected exact reviewed 25-item"):
        review._validate_gap_input(bad_count_gap)

    s1, s1_sha, s1_res = _make_sequence_zip(tmp_path, name="s1.zip", manifest_override={"schema": "wrong"})
    monkeypatch.setattr(review, "ACCEPTED_SEQUENCE_ZIP_SHA256", s1_sha)
    monkeypatch.setattr(review, "ACCEPTED_SEQUENCE_RESULT_SHA256", s1_res)
    with pytest.raises(ValueError, match="unexpected sequence manifest schema"):
        review._validate_sequence_input(s1)

    s2, s2_sha, s2_res = _make_sequence_zip(tmp_path, name="s2.zip", result_override={"schema": "wrong"})
    monkeypatch.setattr(review, "ACCEPTED_SEQUENCE_ZIP_SHA256", s2_sha)
    monkeypatch.setattr(review, "ACCEPTED_SEQUENCE_RESULT_SHA256", s2_res)
    with pytest.raises(ValueError, match="unexpected sequence result schema"):
        review._validate_sequence_input(s2)

    s3, s3_sha, _ = _make_sequence_zip(tmp_path, name="s3.zip")
    monkeypatch.setattr(review, "ACCEPTED_SEQUENCE_ZIP_SHA256", s3_sha)
    monkeypatch.setattr(review, "ACCEPTED_SEQUENCE_RESULT_SHA256", "f" * 64)
    with pytest.raises(ValueError, match="not the accepted live result"):
        review._validate_sequence_input(s3)

    s4, s4_sha, s4_res = _make_sequence_zip(tmp_path, name="s4.zip", manifest_override={"result_sha256": "0" * 64})
    monkeypatch.setattr(review, "ACCEPTED_SEQUENCE_ZIP_SHA256", s4_sha)
    monkeypatch.setattr(review, "ACCEPTED_SEQUENCE_RESULT_SHA256", s4_res)
    with pytest.raises(ValueError, match="sequence result SHA-256 does not match manifest"):
        review._validate_sequence_input(s4)

    s5, s5_sha, s5_res = _make_sequence_zip(tmp_path, name="s5.zip", result_override={"status": "failed"})
    monkeypatch.setattr(review, "ACCEPTED_SEQUENCE_ZIP_SHA256", s5_sha)
    monkeypatch.setattr(review, "ACCEPTED_SEQUENCE_RESULT_SHA256", s5_res)
    with pytest.raises(ValueError, match="sequence evidence identity/read-only contract is invalid"):
        review._validate_sequence_input(s5)

    s6, s6_sha, s6_res = _make_sequence_zip(tmp_path, name="s6.zip", omit_pair=True)
    monkeypatch.setattr(review, "ACCEPTED_SEQUENCE_ZIP_SHA256", s6_sha)
    monkeypatch.setattr(review, "ACCEPTED_SEQUENCE_RESULT_SHA256", s6_res)
    with pytest.raises(ValueError, match="not the accepted eight-pair scope"):
        review._validate_sequence_input(s6)
