from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
import typer
from typer.testing import CliRunner

import video_channel_manager.wave_engine.cli as wave_cli
from video_channel_manager.cli.app import app
from video_channel_manager.wave_engine import EvidenceArtifact, ProjectBinding, WaveSourceEvidence
from video_channel_manager.wave_engine.canonical import file_sha256, write_json_atomic
from video_channel_manager.wave_engine.models import (
    MutationClass,
    OperationStatus,
    WaveApplyIntent,
    WaveOperationResult,
    WaveOperationSpec,
    WavePlan,
    WaveResult,
    WaveStatus,
)


runner = CliRunner()


def _source(path: Path, repository_root: Path) -> WaveSourceEvidence:
    artifact = repository_root / "source.json"
    artifact.write_text('{"source":true}\n', encoding="utf-8")
    source = WaveSourceEvidence.build(
        project=ProjectBinding(project_key="legendary-poet", community_id=235216998, owner_id=-235216998),
        policy_version="policy-v1",
        artifacts=(EvidenceArtifact(path="source.json", sha256=file_sha256(artifact)),),
    )
    write_json_atomic(path, source.model_dump(mode="json"))
    return source


def _wall_retry_documents(tmp_path: Path) -> tuple[WaveSourceEvidence, WavePlan, WaveApplyIntent]:
    source_path = tmp_path / "source-evidence.json"
    source = _source(source_path, tmp_path)
    plan = WavePlan.build(
        source=source,
        specs=(
            WaveOperationSpec(
                order_key="000001",
                operation_kind=wave_cli.VK_VIDEO_WALL_OPERATION_KIND,
                mutation_class=MutationClass.AMBIGUOUS_MUTATION,
                payload={"test": "wall"},
            ),
        ),
    )
    plan_path = tmp_path / "plan.json"
    write_json_atomic(plan_path, plan.model_dump(mode="json"))
    intent = WaveApplyIntent.build(
        source=source,
        source_path="source-evidence.json",
        source_file_sha256=file_sha256(source_path),
        plan=plan,
        plan_path="plan.json",
        plan_file_sha256=file_sha256(plan_path),
        enable_provider_writes=True,
    )
    return source, plan, intent


def _write_wall_retry_journal(
    journal: Path,
    plan: WavePlan,
    intent: WaveApplyIntent,
    *,
    retry_safe: bool = True,
    error_kind: str = "rejected_before_dispatch",
    error_message: str = "test failure",
) -> WaveResult:
    journal.mkdir(parents=True)
    operation = plan.operations[0]
    operation_result = WaveOperationResult(
        operation_id=operation.operation_id,
        status=OperationStatus.FAILED,
        attempt_count=1,
        retry_safe=retry_safe,
        unknown_requires_reconciliation=False,
        evidence={},
        error_kind=error_kind,
        error_message=error_message,
    )
    result = WaveResult.build(
        plan=plan,
        status=WaveStatus.FAILED,
        operations=(operation_result,),
    )
    write_json_atomic(
        journal / "preflight-summary.json",
        {
            "schema_name": "video-manager.wave-preflight",
            "schema_version": 1,
            "status": "passed",
            "plan_self_digest": plan.self_digest,
            "apply_intent_self_digest": intent.self_digest,
            "source_snapshot_id": plan.source_snapshot_id,
            "operation_set_digest": plan.operation_set_digest,
            "operation_count": 1,
        },
    )
    write_json_atomic(
        journal / f"{operation.sequence:06d}-{operation.operation_id}.json",
        {
            "schema_name": "video-manager.wave-operation-journal",
            "schema_version": 1,
            "stage": "result_committed",
            "plan_self_digest": plan.self_digest,
            "apply_intent_self_digest": intent.self_digest,
            "operation": operation.model_dump(mode="json"),
            "result": operation_result.model_dump(mode="json"),
        },
    )
    write_json_atomic(journal / "result.json", result.model_dump(mode="json"))
    return result


def test_wave_cli_build_validate_preview_and_source_verify(tmp_path: Path) -> None:
    source_path = tmp_path / "source-evidence.json"
    _source(source_path, tmp_path)
    operations_path = tmp_path / "operations.json"
    operations_path.write_text(
        json.dumps(
            [
                {
                    "order_key": "000001",
                    "operation_kind": "inventory.read",
                    "mutation_class": "safe_read",
                    "payload": {"scope": "videos"},
                }
            ]
        ),
        encoding="utf-8",
    )
    plan_path = tmp_path / "plan.json"

    verify = runner.invoke(
        app,
        ["wave", "source", "verify", str(source_path), "--repository-root", str(tmp_path)],
    )
    build = runner.invoke(
        app,
        [
            "wave",
            "plan",
            "build",
            "--source",
            str(source_path),
            "--operations",
            str(operations_path),
            "--output",
            str(plan_path),
            "--repository-root",
            str(tmp_path),
        ],
    )
    validate = runner.invoke(app, ["wave", "plan", "validate", str(plan_path)])
    preview = runner.invoke(app, ["wave", "preview", str(plan_path)])

    assert verify.exit_code == 0, verify.output
    assert build.exit_code == 0, build.output
    assert validate.exit_code == 0, validate.output
    assert preview.exit_code == 0, preview.output
    assert "legendary-poet" in preview.output
    assert "Operations" in preview.output


def test_wave_cli_rejects_tampered_source_artifact_and_plan(tmp_path: Path) -> None:
    source_path = tmp_path / "source-evidence.json"
    _source(source_path, tmp_path)
    (tmp_path / "source.json").write_text('{"tampered":true}\n', encoding="utf-8")
    verify = runner.invoke(
        app,
        ["wave", "source", "verify", str(source_path), "--repository-root", str(tmp_path)],
    )
    assert verify.exit_code != 0
    assert "SHA-256 mismatch" in verify.output

    _source(source_path, tmp_path)
    operations_path = tmp_path / "operations.json"
    operations_path.write_text(
        '[{"order_key":"000001","operation_kind":"inventory.read","mutation_class":"safe_read","payload":{}}]',
        encoding="utf-8",
    )
    plan_path = tmp_path / "plan.json"
    build = runner.invoke(
        app,
        [
            "wave",
            "plan",
            "build",
            "--source",
            str(source_path),
            "--operations",
            str(operations_path),
            "--output",
            str(plan_path),
            "--repository-root",
            str(tmp_path),
        ],
    )
    assert build.exit_code == 0, build.output
    payload = json.loads(plan_path.read_text(encoding="utf-8"))
    payload["source_snapshot_id"] = "0" * 64
    plan_path.write_text(json.dumps(payload), encoding="utf-8")

    result = runner.invoke(app, ["wave", "plan", "validate", str(plan_path)])
    assert result.exit_code != 0
    assert "Invalid WavePlan" in result.output


def test_video_wall_retry_safe_journal_uses_fresh_sibling_and_preserves_evidence(tmp_path: Path) -> None:
    _source, plan, intent = _wall_retry_documents(tmp_path)
    journal = tmp_path / "journal"
    _write_wall_retry_journal(journal, plan, intent)
    before = {path.name: path.read_bytes() for path in journal.iterdir() if path.is_file()}

    resolved = wave_cli._resolve_video_wall_apply_journal(
        requested_journal_directory=journal,
        repository_root=tmp_path,
        plan=plan,
        intent=intent,
    )

    assert resolved == tmp_path / "journal-retry-001"
    assert not resolved.exists()
    after = {path.name: path.read_bytes() for path in journal.iterdir() if path.is_file()}
    assert after == before


def test_video_wall_retry_safe_journal_advances_only_across_valid_failed_attempts(tmp_path: Path) -> None:
    _source, plan, intent = _wall_retry_documents(tmp_path)
    journal = tmp_path / "journal"
    _write_wall_retry_journal(journal, plan, intent)
    _write_wall_retry_journal(tmp_path / "journal-retry-001", plan, intent)

    resolved = wave_cli._resolve_video_wall_apply_journal(
        requested_journal_directory=journal,
        repository_root=tmp_path,
        plan=plan,
        intent=intent,
    )

    assert resolved == tmp_path / "journal-retry-002"


def test_video_wall_retry_safe_journal_accepts_legacy_wall_get_flood_result(tmp_path: Path) -> None:
    _source, plan, intent = _wall_retry_documents(tmp_path)
    journal = tmp_path / "journal"
    _write_wall_retry_journal(journal, plan, intent)
    _write_wall_retry_journal(
        tmp_path / "journal-retry-001",
        plan,
        intent,
        retry_safe=False,
        error_kind="provider_rejected",
        error_message=wave_cli.VK_VIDEO_WALL_LEGACY_PREFLIGHT_FLOOD_ERROR,
    )

    resolved = wave_cli._resolve_video_wall_apply_journal(
        requested_journal_directory=journal,
        repository_root=tmp_path,
        plan=plan,
        intent=intent,
    )

    assert resolved == tmp_path / "journal-retry-002"


def test_video_wall_retry_safe_journal_rejects_provider_dispatched_failure(tmp_path: Path) -> None:
    _source, plan, intent = _wall_retry_documents(tmp_path)
    journal = tmp_path / "journal"
    _write_wall_retry_journal(
        journal,
        plan,
        intent,
        retry_safe=False,
        error_kind="provider_rejected",
    )

    with pytest.raises(ValueError, match="not explicitly retry-safe before provider dispatch"):
        wave_cli._resolve_video_wall_apply_journal(
            requested_journal_directory=journal,
            repository_root=tmp_path,
            plan=plan,
            intent=intent,
        )


def test_video_wall_retry_safe_journal_rejects_tampered_operation_binding(tmp_path: Path) -> None:
    _source, plan, intent = _wall_retry_documents(tmp_path)
    journal = tmp_path / "journal"
    _write_wall_retry_journal(journal, plan, intent)
    operation = plan.operations[0]
    operation_path = journal / f"{operation.sequence:06d}-{operation.operation_id}.json"
    payload = json.loads(operation_path.read_text(encoding="utf-8"))
    payload["apply_intent_self_digest"] = "0" * 64
    operation_path.write_text(json.dumps(payload), encoding="utf-8")

    with pytest.raises(ValueError, match="incomplete or does not bind"):
        wave_cli._resolve_video_wall_apply_journal(
            requested_journal_directory=journal,
            repository_root=tmp_path,
            plan=plan,
            intent=intent,
        )


def test_wave_apply_exception_after_new_journal_is_unknown_not_retry_safe(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    journal = tmp_path / "journal"
    plan = SimpleNamespace(
        operations=(SimpleNamespace(operation_kind=wave_cli.VK_VIDEO_OPERATION_KIND),),
    )
    monkeypatch.setattr(
        wave_cli,
        "_validated_apply_documents",
        lambda **_kwargs: (object(), plan, object()),
    )

    class DummyAdapter:
        def __init__(self, **_kwargs: object) -> None:
            pass

        def close(self) -> None:
            pass

    class FailingEngine:
        def apply(self, **kwargs: object) -> None:
            journal_directory = kwargs["journal_directory"]
            assert isinstance(journal_directory, Path)
            journal_directory.mkdir()
            raise OSError("result commit failed")

    monkeypatch.setattr(wave_cli, "VkNativeVideoUploadAdapter", DummyAdapter)
    monkeypatch.setattr(wave_cli, "WaveEngine", FailingEngine)

    with pytest.raises(typer.Exit) as exc_info:
        wave_cli.apply(
            source_path=tmp_path / "source.json",
            plan_path=tmp_path / "plan.json",
            intent_path=tmp_path / "intent.json",
            repository_root=tmp_path,
            journal_directory=journal,
            vk_account="legendary-poet",
            enable_provider_writes=True,
        )

    assert exc_info.value.exit_code == 4


def test_wave_apply_rejection_before_journal_remains_known_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    journal = tmp_path / "journal"
    plan = SimpleNamespace(
        operations=(SimpleNamespace(operation_kind=wave_cli.VK_VIDEO_OPERATION_KIND),),
    )
    monkeypatch.setattr(
        wave_cli,
        "_validated_apply_documents",
        lambda **_kwargs: (object(), plan, object()),
    )

    class DummyAdapter:
        def __init__(self, **_kwargs: object) -> None:
            pass

        def close(self) -> None:
            pass

    class RejectingEngine:
        def apply(self, **_kwargs: object) -> None:
            raise ValueError("preflight rejected")

    monkeypatch.setattr(wave_cli, "VkNativeVideoUploadAdapter", DummyAdapter)
    monkeypatch.setattr(wave_cli, "WaveEngine", RejectingEngine)

    with pytest.raises(typer.Exit) as exc_info:
        wave_cli.apply(
            source_path=tmp_path / "source.json",
            plan_path=tmp_path / "plan.json",
            intent_path=tmp_path / "intent.json",
            repository_root=tmp_path,
            journal_directory=journal,
            vk_account="legendary-poet",
            enable_provider_writes=True,
        )

    assert exc_info.value.exit_code == 3
    assert not journal.exists()


def test_wave_apply_routes_lord_god_wall_plan_to_lord_god_adapter(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    journal = tmp_path / "journal"
    plan = SimpleNamespace(
        operations=(SimpleNamespace(operation_kind=wave_cli.LORD_GOD_WALL_OPERATION_KIND),),
    )
    monkeypatch.setattr(
        wave_cli,
        "_validated_apply_documents",
        lambda **_kwargs: (object(), plan, object()),
    )
    constructed: list[dict[str, object]] = []

    class DummyLordGodAdapter:
        def __init__(self, **kwargs: object) -> None:
            constructed.append(kwargs)

        def close(self) -> None:
            pass

    class WrongAdapter:
        def __init__(self, **_kwargs: object) -> None:
            raise AssertionError("Legendary Poet wall adapter must not be selected")

    class SuccessfulEngine:
        def apply(self, **_kwargs: object) -> object:
            return SimpleNamespace(
                status=wave_cli.WaveStatus.SUCCEEDED,
                operations=(object(),),
            )

    monkeypatch.setattr(wave_cli, "LordGodPostponedWallAdapter", DummyLordGodAdapter)
    monkeypatch.setattr(wave_cli, "VkPostponedVideoWallAdapter", WrongAdapter)
    monkeypatch.setattr(wave_cli, "WaveEngine", SuccessfulEngine)

    wave_cli.apply(
        source_path=tmp_path / "source.json",
        plan_path=tmp_path / "plan.json",
        intent_path=tmp_path / "intent.json",
        repository_root=tmp_path,
        journal_directory=journal,
        vk_account="legendary-poet",
        enable_provider_writes=True,
    )

    assert constructed == [{"account_alias": "legendary-poet", "repository_root": tmp_path}]


def test_wave_reconcile_routes_lord_god_wall_plan_to_lord_god_adapter(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    plan = SimpleNamespace(
        operations=(SimpleNamespace(operation_kind=wave_cli.LORD_GOD_WALL_OPERATION_KIND),),
    )
    request = SimpleNamespace(
        self_digest="request-digest",
        assert_matches=lambda _plan, _result: None,
    )
    result = object()

    def fake_read_model(_path: Path, model: object) -> object:
        if model is wave_cli.WaveReconciliationRequest:
            return request
        if model is wave_cli.WavePlan:
            return plan
        if model is wave_cli.WaveResult:
            return result
        raise AssertionError(f"unexpected model: {model}")

    constructed: list[dict[str, object]] = []

    class DummyLordGodAdapter:
        def __init__(self, **kwargs: object) -> None:
            constructed.append(kwargs)

        def close(self) -> None:
            pass

    class WrongAdapter:
        def __init__(self, **_kwargs: object) -> None:
            raise AssertionError("Legendary Poet wall adapter must not be selected")

    class SuccessfulEngine:
        def reconcile(self, **_kwargs: object) -> object:
            return SimpleNamespace(self_digest="reconciliation-digest")

    monkeypatch.setattr(wave_cli, "_read_model", fake_read_model)
    monkeypatch.setattr(wave_cli, "LordGodPostponedWallAdapter", DummyLordGodAdapter)
    monkeypatch.setattr(wave_cli, "VkPostponedVideoWallAdapter", WrongAdapter)
    monkeypatch.setattr(wave_cli, "WaveEngine", SuccessfulEngine)

    wave_cli.reconcile(
        request_path=tmp_path / "request.json",
        plan_path=tmp_path / "plan.json",
        result_path=tmp_path / "result.json",
        output_path=tmp_path / "reconciliation.json",
        repository_root=tmp_path,
        vk_account="legendary-poet",
    )

    assert constructed == [{"account_alias": "legendary-poet", "repository_root": tmp_path}]


@pytest.mark.parametrize("has_owner_proof", [False, True])
def test_video_prepare_cli_explicit_owner_absence_attestation_routing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    has_owner_proof: bool,
) -> None:
    captured: list[dict[str, object]] = []

    def fake_prepare_vk_video_wave(**kwargs: object) -> dict[str, object]:
        captured.append(kwargs)
        return {
            "owner_creator_absence_evidence_attached": has_owner_proof,
            "project_key": "legendary-poet",
            "canary_id": "yt-1",
            "provider_writes": 0,
            "canary": {"request_path": "wave/canary/request.json", "request_sha256": "sha256:test"},
            "batch": None,
        }

    monkeypatch.setattr(wave_cli, "prepare_vk_video_wave", fake_prepare_vk_video_wave)
    args = [
        "wave",
        "video",
        "prepare",
        "--project",
        "legendary-poet",
        "--source-audit",
        str(tmp_path / "youtube.json"),
        "--candidate-id",
        "yt-1",
        "--canary-id",
        "yt-1",
        "--output-root",
        str(tmp_path / "wave"),
        "--repository-root",
        str(tmp_path),
    ]
    if has_owner_proof:
        args.extend(["--owner-absence-evidence", str(tmp_path / "owner-proof.json")])
        args.append("--reviewed-short-horizontal-video")

    result = runner.invoke(app, args)

    assert result.exit_code == 0, result.output
    assert len(captured) == 1
    assert captured[0]["project_key"] == "legendary-poet"
    assert captured[0]["candidate_ids"] == ["yt-1"]
    assert captured[0]["owner_absence_evidence_path"] == (tmp_path / "owner-proof.json" if has_owner_proof else None)
    assert captured[0]["reviewed_short_horizontal_video"] is has_owner_proof
    assert "provider_writes=0" in result.output
    assert ("BLOCKED FOR NEW PROVIDER UPLOAD" in result.output) is not has_owner_proof


def test_video_prepare_cli_invalid_owner_evidence_fails_closed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def forbidden_prepare(**_kwargs: object) -> None:
        raise wave_cli.VkVideoPreparationError("incomplete native Creator inventory")

    monkeypatch.setattr(wave_cli, "prepare_vk_video_wave", forbidden_prepare)
    result = runner.invoke(
        app,
        [
            "wave",
            "video",
            "prepare",
            "--project",
            "legendary-poet",
            "--source-audit",
            str(tmp_path / "youtube.json"),
            "--candidate-id",
            "yt-1",
            "--canary-id",
            "yt-1",
            "--output-root",
            str(tmp_path / "wave"),
            "--owner-absence-evidence",
            str(tmp_path / "incomplete-proof.json"),
        ],
    )

    assert result.exit_code == 2
    assert "incomplete native Creator inventory" in result.output


def test_wave_cli_article_prepare_result_verify_and_schema_documents(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from video_channel_manager.wave_engine.models import (
        WaveReconciliationRequest,
        WaveReconciliationResult,
    )

    schemas = wave_cli.schema_documents()
    assert schemas

    # article prepare success + failure
    monkeypatch.setattr(
        wave_cli,
        "prepare_legendary_poet_article_wave",
        lambda **_kw: {
            "assets": 10,
            "policy_sha256": "sha256:p",
            "canary": {"request_path": "c.json", "request_sha256": "sha256:c"},
            "batch": {"request_path": "b.json", "request_sha256": "sha256:b"},
        },
    )
    ok_prep = runner.invoke(app, ["wave", "article", "prepare", str(tmp_path / "p.json")])
    assert ok_prep.exit_code == 0

    monkeypatch.setattr(
        wave_cli,
        "prepare_legendary_poet_article_wave",
        lambda **_kw: (_ for _ in ()).throw(wave_cli.ArticlePreparationError("bad policy")),
    )
    bad_prep = runner.invoke(app, ["wave", "article", "prepare", str(tmp_path / "p.json")])
    assert bad_prep.exit_code == 2

    # result verify & verify-reconciliation
    _source_obj, plan, intent = _wall_retry_documents(tmp_path)
    journal = tmp_path / "journal"
    result_obj = _write_wall_retry_journal(journal, plan, intent)
    res_ver = runner.invoke(
        app,
        ["wave", "result", "verify", str(journal / "result.json"), "--plan", str(tmp_path / "plan.json")],
    )
    assert res_ver.exit_code == 0

    # Build unknown result + reconciliation request + reconciliation result
    op = plan.operations[0]
    unk_op = WaveOperationResult(
        operation_id=op.operation_id,
        status=OperationStatus.UNKNOWN_REQUIRES_RECONCILIATION,
        attempt_count=1,
        retry_safe=False,
        unknown_requires_reconciliation=True,
        evidence={},
        error_kind="unknown",
        error_message="lost",
    )
    unk_res = WaveResult.build(
        plan=plan,
        status=WaveStatus.UNKNOWN_REQUIRES_RECONCILIATION,
        operations=(unk_op,),
    )
    unk_res_path = tmp_path / "unk-result.json"
    write_json_atomic(unk_res_path, unk_res.model_dump(mode="json"))

    req = WaveReconciliationRequest.build(plan=plan, result=unk_res)
    req_path = tmp_path / "rec-req.json"
    write_json_atomic(req_path, req.model_dump(mode="json"))

    rec_res = WaveReconciliationResult.build(
        request=req,
        operations=(
            WaveOperationResult(
                operation_id=op.operation_id,
                status=OperationStatus.RECONCILED,
                attempt_count=1,
                retry_safe=False,
                unknown_requires_reconciliation=False,
                evidence={"remote_id": "1"},
            ),
        ),
    )
    rec_res_path = tmp_path / "rec-res.json"
    write_json_atomic(rec_res_path, rec_res.model_dump(mode="json"))

    ver_rec = runner.invoke(
        app,
        ["wave", "result", "verify-reconciliation", str(rec_res_path), "--request", str(req_path)],
    )
    assert ver_rec.exit_code == 0
    _ = result_obj


def test_wave_cli_video_prepare_preview_labels_and_helpers(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _source_obj, plan, _intent = _wall_retry_documents(tmp_path)

    # preview
    res_prev = runner.invoke(app, ["wave", "preview", str(tmp_path / "plan.json")])
    assert res_prev.exit_code == 0
    assert "Wave plan preview" in res_prev.output

    # video prepare pass & fail
    monkeypatch.setattr(
        wave_cli,
        "prepare_vk_video_wave",
        lambda **_kw: {
            "owner_creator_absence_evidence_attached": False,
            "project_key": "legendary-poet",
            "canary_id": "vid1",
            "canary": {"request_path": "c.json", "request_sha256": "sha256:c"},
            "batch": {"request_path": "b.json", "request_sha256": "sha256:b"},
        },
    )
    res_vp = runner.invoke(
        app,
        [
            "wave",
            "video",
            "prepare",
            "--project",
            "legendary-poet",
            "--source-audit",
            str(tmp_path / "a.json"),
            "--candidate-id",
            "vid1",
            "--canary-id",
            "vid1",
            "--output-root",
            str(tmp_path / "out"),
        ],
    )
    assert res_vp.exit_code == 0
    assert "BLOCKED FOR NEW PROVIDER UPLOAD" in res_vp.output

    monkeypatch.setattr(
        wave_cli,
        "prepare_vk_video_wave",
        lambda **_kw: (_ for _ in ()).throw(wave_cli.VkVideoPreparationError("bad video")),
    )
    assert (
        runner.invoke(
            app,
            [
                "wave",
                "video",
                "prepare",
                "--project",
                "legendary-poet",
                "--source-audit",
                str(tmp_path / "a.json"),
                "--candidate-id",
                "vid1",
                "--canary-id",
                "vid1",
                "--output-root",
                str(tmp_path / "out"),
            ],
        ).exit_code
        == 2
    )

    # _plan_label branches & schema_documents / load_json_object
    assert wave_cli._plan_label(plan) == "VK video wall"
    for kind, pol, expected in [
        (wave_cli.VK_ARTICLE_OPERATION_KIND, "policy-v1", "Article"),
        (wave_cli.VK_VIDEO_OPERATION_KIND, "policy-v1", "VK video"),
        (wave_cli.LORD_GOD_WALL_OPERATION_KIND, "policy-v1", "Lord God VK wall"),
        (wave_cli.YOUTUBE_COMMENT_OPERATION_KIND, wave_cli.YOUTUBE_COMMENT_POLICY_VERSION, "Lord God YouTube comment"),
        ("custom.unknown", "policy-v1", "Wave"),
    ]:
        src = WaveSourceEvidence.build(
            project=ProjectBinding(project_key="legendary-poet", community_id=235216998, owner_id=-235216998),
            policy_version=pol,
            artifacts=(EvidenceArtifact(path="source.json", sha256=file_sha256(tmp_path / "source.json")),),
        )
        p = WavePlan.build(
            source=src,
            specs=(
                WaveOperationSpec(
                    order_key="000001",
                    operation_kind=kind,
                    mutation_class=MutationClass.AMBIGUOUS_MUTATION,
                    payload={"k": 1},
                ),
            ),
        )
        assert wave_cli._plan_label(p) == expected

    schemas = wave_cli.schema_documents()
    assert schemas
    assert wave_cli.load_json_object(tmp_path / "source.json") == {"source": True}


def test_wave_cli_validated_apply_documents_and_apply_reconcile_paths(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from video_channel_manager.wave_engine.models import WaveReconciliationRequest

    source, plan, intent = _wall_retry_documents(tmp_path)
    source_path = tmp_path / "source-evidence.json"
    plan_path = tmp_path / "plan.json"
    intent_path = tmp_path / "intent.json"
    write_json_atomic(intent_path, intent.model_dump(mode="json"))

    # Happy path of _validated_apply_documents
    s_ok, p_ok, i_ok = wave_cli._validated_apply_documents(
        source_path=source_path,
        plan_path=plan_path,
        intent_path=intent_path,
        repository_root=tmp_path,
        enable_provider_writes=True,
    )
    assert p_ok.self_digest == plan.self_digest
    assert s_ok.self_digest == source.self_digest
    assert i_ok.self_digest == intent.self_digest

    # Provider-write confirmation mismatch
    with pytest.raises(typer.BadParameter, match="provider-write confirmation"):
        wave_cli._validated_apply_documents(
            source_path=source_path,
            plan_path=plan_path,
            intent_path=intent_path,
            repository_root=tmp_path,
            enable_provider_writes=False,
        )

    # Source path mismatch
    alt_source_path = tmp_path / "alt-source.json"
    write_json_atomic(alt_source_path, source.model_dump(mode="json"))
    with pytest.raises(typer.BadParameter, match="source path differs"):
        wave_cli._validated_apply_documents(
            source_path=alt_source_path,
            plan_path=plan_path,
            intent_path=intent_path,
            repository_root=tmp_path,
            enable_provider_writes=True,
        )

    # Plan path mismatch
    alt_plan_path = tmp_path / "alt-plan.json"
    write_json_atomic(alt_plan_path, plan.model_dump(mode="json"))
    with pytest.raises(typer.BadParameter, match="plan path differs"):
        wave_cli._validated_apply_documents(
            source_path=source_path,
            plan_path=alt_plan_path,
            intent_path=intent_path,
            repository_root=tmp_path,
            enable_provider_writes=True,
        )

    # Source file SHA-256 differs (whitespace change preserving JSON model)
    source_path.write_text(source_path.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    with pytest.raises(typer.BadParameter, match="source evidence file SHA-256"):
        wave_cli._validated_apply_documents(
            source_path=source_path,
            plan_path=plan_path,
            intent_path=intent_path,
            repository_root=tmp_path,
            enable_provider_writes=True,
        )
    write_json_atomic(source_path, source.model_dump(mode="json"))

    # Plan file SHA-256 differs
    plan_path.write_text(plan_path.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    with pytest.raises(typer.BadParameter, match="plan file SHA-256"):
        wave_cli._validated_apply_documents(
            source_path=source_path,
            plan_path=plan_path,
            intent_path=intent_path,
            repository_root=tmp_path,
            enable_provider_writes=True,
        )
    write_json_atomic(plan_path, plan.model_dump(mode="json"))

    # Missing --journal-directory in apply
    res_no_j = runner.invoke(
        app,
        [
            "wave",
            "apply",
            "--source",
            str(source_path),
            "--plan",
            str(plan_path),
            "--intent",
            str(intent_path),
            "--repository-root",
            str(tmp_path),
            "--enable-provider-writes",
        ],
    )
    assert res_no_j.exit_code == 2

    # Retry journal outside repo root rejected (exit 3)
    res_outside = runner.invoke(
        app,
        [
            "wave",
            "apply",
            "--source",
            str(source_path),
            "--plan",
            str(plan_path),
            "--intent",
            str(intent_path),
            "--journal-directory",
            str(tmp_path.parent / "outside-journal"),
            "--repository-root",
            str(tmp_path),
            "--enable-provider-writes",
        ],
    )
    assert res_outside.exit_code == 3

    # Apply with mocked adapter & WaveEngine returning UNKNOWN_RECONCILIATION (exit 4) and FAILED (exit 3)
    closed_calls: list[bool] = []

    class _StubAdapter:
        def __init__(self, **_kw: object) -> None:
            pass

        def close(self) -> None:
            closed_calls.append(True)

    monkeypatch.setattr(wave_cli, "VkPostponedVideoWallAdapter", _StubAdapter)

    for status, expected_exit in (
        (WaveStatus.UNKNOWN_REQUIRES_RECONCILIATION, 4),
        (WaveStatus.FAILED, 3),
    ):
        monkeypatch.setattr(
            wave_cli,
            "WaveEngine",
            lambda st=status: SimpleNamespace(apply=lambda **_kw: SimpleNamespace(status=st, operations=(1,))),
        )
        res_apply = runner.invoke(
            app,
            [
                "wave",
                "apply",
                "--source",
                str(source_path),
                "--plan",
                str(plan_path),
                "--intent",
                str(intent_path),
                "--journal-directory",
                str(tmp_path / f"j-{expected_exit}"),
                "--repository-root",
                str(tmp_path),
                "--enable-provider-writes",
            ],
        )
        assert res_apply.exit_code == expected_exit, res_apply.output
    assert len(closed_calls) == 2

    # Unregistered operation kind in apply -> exit 3
    unreg_plan = WavePlan.build(
        source=source,
        specs=(
            WaveOperationSpec(
                order_key="000001",
                operation_kind="custom.unregistered",
                mutation_class=MutationClass.SAFE_READ,
                payload={"x": 1},
            ),
        ),
    )
    unreg_plan_path = tmp_path / "unreg-plan.json"
    write_json_atomic(unreg_plan_path, unreg_plan.model_dump(mode="json"))
    unreg_intent = WaveApplyIntent.build(
        source=source,
        source_path="source-evidence.json",
        source_file_sha256=file_sha256(source_path),
        plan=unreg_plan,
        plan_path="unreg-plan.json",
        plan_file_sha256=file_sha256(unreg_plan_path),
        enable_provider_writes=False,
    )
    unreg_intent_path = tmp_path / "unreg-intent.json"
    write_json_atomic(unreg_intent_path, unreg_intent.model_dump(mode="json"))
    res_unreg = runner.invoke(
        app,
        [
            "wave",
            "apply",
            "--source",
            str(source_path),
            "--plan",
            str(unreg_plan_path),
            "--intent",
            str(unreg_intent_path),
            "--journal-directory",
            str(tmp_path / "j-unreg"),
            "--repository-root",
            str(tmp_path),
        ],
    )
    assert res_unreg.exit_code == 3

    # Reconcile CLI: happy path + error path
    unknown_op_res = WaveOperationResult(
        operation_id=plan.operations[0].operation_id,
        status=OperationStatus.UNKNOWN_REQUIRES_RECONCILIATION,
        attempt_count=1,
        retry_safe=False,
        unknown_requires_reconciliation=True,
        evidence={},
        error_kind="unknown_provider_outcome",
        error_message="lost",
    )
    unknown_result = WaveResult.build(
        plan=plan,
        status=WaveStatus.UNKNOWN_REQUIRES_RECONCILIATION,
        operations=(unknown_op_res,),
    )
    result_path = tmp_path / "unknown-result.json"
    write_json_atomic(result_path, unknown_result.model_dump(mode="json"))
    req = WaveReconciliationRequest.build(
        plan=plan,
        result=unknown_result,
    )
    req_path = tmp_path / "reconcile-req.json"
    write_json_atomic(req_path, req.model_dump(mode="json"))

    monkeypatch.setattr(
        wave_cli,
        "WaveEngine",
        lambda: SimpleNamespace(reconcile=lambda **_kw: SimpleNamespace(self_digest="sha256:rec")),
    )
    res_rec = runner.invoke(
        app,
        [
            "wave",
            "reconcile",
            str(req_path),
            "--plan",
            str(plan_path),
            "--result",
            str(result_path),
            "--output",
            str(tmp_path / "rec-out.json"),
            "--repository-root",
            str(tmp_path),
        ],
    )
    assert res_rec.exit_code == 0, res_rec.output

    monkeypatch.setattr(
        wave_cli,
        "WaveEngine",
        lambda: SimpleNamespace(reconcile=lambda **_kw: (_ for _ in ()).throw(RuntimeError("reconcile boom"))),
    )
    res_rec_err = runner.invoke(
        app,
        [
            "wave",
            "reconcile",
            str(req_path),
            "--plan",
            str(plan_path),
            "--result",
            str(result_path),
            "--output",
            str(tmp_path / "rec-out2.json"),
            "--repository-root",
            str(tmp_path),
        ],
    )
    assert res_rec_err.exit_code == 3
