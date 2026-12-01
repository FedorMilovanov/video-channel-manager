from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from video_channel_manager.wave_engine import (
    EvidenceArtifact,
    MutationClass,
    OperationStatus,
    ProjectBinding,
    UnknownProviderOutcomeError,
    WaveApplyIntent,
    WaveEngine,
    WaveOperation,
    WaveOperationResult,
    WaveOperationSpec,
    WavePlan,
    WaveReconciliationRequest,
    WaveResult,
    WaveSourceEvidence,
    WaveStatus,
)
from video_channel_manager.wave_engine.canonical import file_sha256, object_sha256, write_json_atomic
from video_channel_manager.wave_engine.engine import KnownProviderRejectionError


def _project() -> ProjectBinding:
    return ProjectBinding(project_key="legendary-poet", community_id=235216998, owner_id=-235216998)


_SOURCE_BYTES = b'{"source":1}\n'


def _source() -> WaveSourceEvidence:
    return WaveSourceEvidence.build(
        project=_project(),
        policy_version="wave-policy-v1",
        artifacts=(EvidenceArtifact(path="data/source.json", sha256=hashlib.sha256(_SOURCE_BYTES).hexdigest()),),
    )


def _plan(*classes: MutationClass) -> WavePlan:
    source = _source()
    specs = tuple(
        WaveOperationSpec(
            order_key=f"{index:06d}",
            operation_kind=f"operation-{index}",
            mutation_class=kind,
            payload={"index": index},
        )
        for index, kind in enumerate(classes)
    )
    return WavePlan.build(source=source, specs=specs)


def _write_plan(path: Path, plan: WavePlan) -> None:
    write_json_atomic(path, plan.model_dump(mode="json"))


def _intent(path: Path, plan: WavePlan, *, enabled: bool) -> WaveApplyIntent:
    root = path.parent
    artifact = root / "data" / "source.json"
    artifact.parent.mkdir(parents=True, exist_ok=True)
    artifact.write_bytes(_SOURCE_BYTES)
    source = _source()
    source_path = root / "source-evidence.json"
    write_json_atomic(source_path, source.model_dump(mode="json"))
    _write_plan(path, plan)
    return WaveApplyIntent.build(
        source=source,
        source_path="source-evidence.json",
        source_file_sha256=file_sha256(source_path),
        plan=plan,
        plan_path="plan.json",
        plan_file_sha256=file_sha256(path),
        enable_provider_writes=enabled,
    )


def _clear_ci(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("CI", "GITHUB_ACTIONS", "TF_BUILD"):
        monkeypatch.delenv(name, raising=False)


def test_source_and_plan_builds_are_deterministic_self_digested_and_ordered() -> None:
    source = _source()
    specs = (
        WaveOperationSpec(
            order_key="b",
            operation_kind="second",
            mutation_class=MutationClass.AMBIGUOUS_MUTATION,
            payload={"value": 2},
        ),
        WaveOperationSpec(
            order_key="a",
            operation_kind="first",
            mutation_class=MutationClass.SAFE_READ,
            payload={"value": 1},
        ),
    )
    first = WavePlan.build(source=source, specs=specs)
    second = WavePlan.build(source=source, specs=tuple(reversed(specs)))

    assert first == second
    assert source.source_snapshot_id == source.compute_source_snapshot_id()
    assert first.self_digest == second.self_digest
    assert first.operation_set_digest == second.operation_set_digest
    assert [operation.order_key for operation in first.operations] == ["a", "b"]
    assert [operation.sequence for operation in first.operations] == [0, 1]
    assert all(operation.operation_id == operation.compute_operation_id() for operation in first.operations)


def test_vk_video_v2_operation_identity_ignores_attempt_snapshot_sequence_and_copy() -> None:
    project = _project()
    first_spec = WaveOperationSpec(
        order_key="2026-09-01-a",
        operation_kind="vk.video.upload",
        mutation_class=MutationClass.AMBIGUOUS_MUTATION,
        payload={
            "source_channel_id": "UC-source",
            "source_video_id": "yt-1",
            "published_title": "Первый заголовок",
        },
    )
    second_spec = WaveOperationSpec(
        order_key="2026-09-11-z",
        operation_kind="vk.video.upload",
        mutation_class=MutationClass.AMBIGUOUS_MUTATION,
        payload={
            "source_channel_id": "UC-source",
            "source_video_id": "yt-1",
            "published_title": "Обновлённый заголовок",
        },
    )
    first = WaveOperation.build(
        sequence=0,
        project=project,
        source_snapshot_id="1" * 64,
        policy_version="vk-native-video-wave-v2",
        spec=first_spec,
    )
    second = WaveOperation.build(
        sequence=7,
        project=project,
        source_snapshot_id="2" * 64,
        policy_version="vk-native-video-wave-v2",
        spec=second_spec,
    )

    assert first.operation_id == second.operation_id


def test_duplicate_operation_order_key_is_rejected() -> None:
    spec = WaveOperationSpec(
        order_key="same",
        operation_kind="read",
        mutation_class=MutationClass.SAFE_READ,
        payload={},
    )
    with pytest.raises(ValueError, match="order_key"):
        WavePlan.build(source=_source(), specs=(spec, spec))


def test_source_artifacts_are_exactly_verified_and_tamper_fails(tmp_path: Path) -> None:
    artifact = tmp_path / "data" / "source.json"
    artifact.parent.mkdir()
    artifact.write_text('{"source":1}\n', encoding="utf-8")
    source = WaveSourceEvidence.build(
        project=_project(),
        policy_version="wave-policy-v1",
        artifacts=(EvidenceArtifact(path="data/source.json", sha256=file_sha256(artifact)),),
    )

    source.verify_artifacts(tmp_path)
    artifact.write_text('{"source":2}\n', encoding="utf-8")
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        source.verify_artifacts(tmp_path)


def test_project_binding_rejects_cross_project_ids_and_numeric_strings() -> None:
    with pytest.raises(ValidationError, match="identity is inconsistent"):
        ProjectBinding(project_key="legendary-poet", community_id=60805374, owner_id=-60805374)

    with pytest.raises(ValidationError):
        ProjectBinding.model_validate(
            {"project_key": "legendary-poet", "community_id": "235216998", "owner_id": -235216998},
            strict=True,
        )


def test_plan_rejects_tamper_reordering_and_missing_coverage() -> None:
    plan = _plan(MutationClass.SAFE_READ, MutationClass.SAFE_READ)
    payload = plan.model_dump(mode="json")
    payload["operations"][0]["payload"]["index"] = 9
    with pytest.raises(ValidationError, match="operation_id mismatch"):
        WavePlan.model_validate_json(json.dumps(payload))

    payload = plan.model_dump(mode="json")
    payload["operations"] = list(reversed(payload["operations"]))
    with pytest.raises(ValidationError, match="deterministically ordered"):
        WavePlan.model_validate_json(json.dumps(payload))


def test_atomic_json_replaces_existing_file_without_bom(tmp_path: Path) -> None:
    path = tmp_path / "nested" / "result.json"
    write_json_atomic(path, {"status": "first"})
    write_json_atomic(path, {"status": "second", "text": "поэт"})

    raw = path.read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf")
    assert json.loads(raw.decode("utf-8")) == {"status": "second", "text": "поэт"}
    assert list(path.parent.glob(f".{path.name}.*.tmp")) == []


class _RecordingAdapter:
    def __init__(self, *, fail_unknown_at: int | None = None) -> None:
        self.calls: list[str] = []
        self.fail_unknown_at = fail_unknown_at

    def execute(self, operation: WaveOperation) -> dict[str, object]:
        self.calls.append(operation.operation_id)
        if self.fail_unknown_at == operation.sequence:
            raise UnknownProviderOutcomeError("response lost after dispatch")
        return {"remote_identity": f"remote-{operation.sequence}"}


def test_engine_executes_each_operation_once_and_commits_structured_evidence(tmp_path: Path) -> None:
    plan = _plan(MutationClass.SAFE_READ, MutationClass.SAFE_READ)
    plan_path = tmp_path / "plan.json"
    intent = _intent(plan_path, plan, enabled=False)
    adapter = _RecordingAdapter()

    result = WaveEngine().apply(
        plan=plan,
        intent=intent,
        adapter=adapter,
        source=_source(),
        repository_root=tmp_path,
        source_file_path=tmp_path / "source-evidence.json",
        plan_file_path=plan_path,
        journal_directory=tmp_path / "journal",
        provider_writes_enabled=False,
    )

    assert result.status is WaveStatus.SUCCEEDED
    assert len(adapter.calls) == 2
    assert [item.status for item in result.operations] == [OperationStatus.SUCCEEDED, OperationStatus.SUCCEEDED]
    assert (tmp_path / "journal" / "preflight-summary.json").is_file()
    assert (tmp_path / "journal" / "result.json").is_file()
    assert len(list((tmp_path / "journal").glob("00000*-*.json"))) == 2


def test_engine_rejects_plan_path_mismatch_digest_mismatch_and_nonempty_journal(tmp_path: Path) -> None:
    plan = _plan(MutationClass.SAFE_READ)
    plan_path = tmp_path / "plan.json"
    intent = _intent(plan_path, plan, enabled=False)
    other = tmp_path / "other.json"
    _write_plan(other, plan)

    with pytest.raises(ValueError, match="supplied plan path"):
        WaveEngine().apply(
            plan=plan,
            intent=intent,
            adapter=_RecordingAdapter(),
            source=_source(),
            repository_root=tmp_path,
            source_file_path=tmp_path / "source-evidence.json",
            plan_file_path=other,
            journal_directory=tmp_path / "journal-a",
            provider_writes_enabled=False,
        )

    plan_path.write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="SHA-256"):
        WaveEngine().apply(
            plan=plan,
            intent=intent,
            adapter=_RecordingAdapter(),
            source=_source(),
            repository_root=tmp_path,
            source_file_path=tmp_path / "source-evidence.json",
            plan_file_path=plan_path,
            journal_directory=tmp_path / "journal-b",
            provider_writes_enabled=False,
        )

    _write_plan(plan_path, plan)
    journal = tmp_path / "journal-c"
    journal.mkdir()
    (journal / "stale.json").write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="already exists"):
        WaveEngine().apply(
            plan=plan,
            intent=intent,
            adapter=_RecordingAdapter(),
            source=_source(),
            repository_root=tmp_path,
            source_file_path=tmp_path / "source-evidence.json",
            plan_file_path=plan_path,
            journal_directory=journal,
            provider_writes_enabled=False,
        )


def test_definite_provider_rejection_is_failed_non_retryable_and_not_unknown(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_ci(monkeypatch)
    plan = _plan(MutationClass.AMBIGUOUS_MUTATION)
    plan_path = tmp_path / "plan.json"
    intent = _intent(plan_path, plan, enabled=True)

    class RejectingAdapter:
        def execute(self, operation: WaveOperation) -> dict[str, object]:
            del operation
            raise KnownProviderRejectionError("VK API 9 in video.save: Flood control")

    result = WaveEngine().apply(
        plan=plan,
        intent=intent,
        adapter=RejectingAdapter(),
        source=_source(),
        repository_root=tmp_path,
        source_file_path=tmp_path / "source-evidence.json",
        plan_file_path=plan_path,
        journal_directory=tmp_path / "journal-provider-reject",
        provider_writes_enabled=True,
    )

    assert result.status is WaveStatus.FAILED
    rejected = result.operations[0]
    assert rejected.status is OperationStatus.FAILED
    assert rejected.retry_safe is False
    assert rejected.unknown_requires_reconciliation is False
    assert rejected.error_kind == "provider_rejected"
    result.assert_matches(plan)


def test_ambiguous_failure_is_unknown_non_retryable_and_never_replayed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clear_ci(monkeypatch)
    plan = _plan(
        MutationClass.SAFE_READ,
        MutationClass.AMBIGUOUS_MUTATION,
        MutationClass.AMBIGUOUS_MUTATION,
    )
    plan_path = tmp_path / "plan.json"
    intent = _intent(plan_path, plan, enabled=True)
    adapter = _RecordingAdapter(fail_unknown_at=1)

    result = WaveEngine().apply(
        plan=plan,
        intent=intent,
        adapter=adapter,
        source=_source(),
        repository_root=tmp_path,
        source_file_path=tmp_path / "source-evidence.json",
        plan_file_path=plan_path,
        journal_directory=tmp_path / "journal",
        provider_writes_enabled=True,
    )

    assert result.status is WaveStatus.UNKNOWN_REQUIRES_RECONCILIATION
    assert adapter.calls == [plan.operations[0].operation_id, plan.operations[1].operation_id]
    unknown = result.operations[1]
    assert unknown.status is OperationStatus.UNKNOWN_REQUIRES_RECONCILIATION
    assert unknown.attempt_count == 1
    assert unknown.retry_safe is False
    assert unknown.unknown_requires_reconciliation is True
    assert result.operations[2].status is OperationStatus.NOT_ATTEMPTED
    assert result.operations[2].attempt_count == 0


def test_ambiguous_mutation_requires_two_confirmations_and_is_blocked_in_ci(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan = _plan(MutationClass.AMBIGUOUS_MUTATION)
    plan_path = tmp_path / "plan.json"
    intent = _intent(plan_path, plan, enabled=True)
    _clear_ci(monkeypatch)

    with pytest.raises(ValueError, match="two explicit"):
        WaveEngine().apply(
            plan=plan,
            intent=intent,
            adapter=_RecordingAdapter(),
            source=_source(),
            repository_root=tmp_path,
            source_file_path=tmp_path / "source-evidence.json",
            plan_file_path=plan_path,
            journal_directory=tmp_path / "journal-a",
            provider_writes_enabled=False,
        )

    monkeypatch.setenv("CI", "true")
    with pytest.raises(ValueError, match="prohibited in CI"):
        WaveEngine().apply(
            plan=plan,
            intent=intent,
            adapter=_RecordingAdapter(),
            source=_source(),
            repository_root=tmp_path,
            source_file_path=tmp_path / "source-evidence.json",
            plan_file_path=plan_path,
            journal_directory=tmp_path / "journal-b",
            provider_writes_enabled=True,
        )


def test_ci_ambiguous_mutation_requires_exact_plan_bound_operator_confirmation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from video_channel_manager.wave_engine.engine import ci_operator_confirmation_for

    plan = _plan(MutationClass.AMBIGUOUS_MUTATION)
    plan_path = tmp_path / "plan.json"
    intent = _intent(plan_path, plan, enabled=True)
    monkeypatch.setenv("GITHUB_ACTIONS", "true")

    # Wrong-plan or free-form confirmations stay prohibited in CI.
    adapter = _RecordingAdapter()
    with pytest.raises(ValueError, match="prohibited in CI"):
        WaveEngine().apply(
            plan=plan,
            intent=intent,
            adapter=adapter,
            source=_source(),
            repository_root=tmp_path,
            source_file_path=tmp_path / "source-evidence.json",
            plan_file_path=plan_path,
            journal_directory=tmp_path / "journal-wrong",
            provider_writes_enabled=True,
            ci_operator_confirmation="WAVE-CI-APPLY:deadbeef:deadbeef",
        )
    assert adapter.calls == []

    # The exact token binds authorization to this plan and operation set.
    result = WaveEngine().apply(
        plan=plan,
        intent=intent,
        adapter=adapter,
        source=_source(),
        repository_root=tmp_path,
        source_file_path=tmp_path / "source-evidence.json",
        plan_file_path=plan_path,
        journal_directory=tmp_path / "journal-confirmed",
        provider_writes_enabled=True,
        ci_operator_confirmation=ci_operator_confirmation_for(plan),
    )
    assert result.status is WaveStatus.SUCCEEDED
    assert adapter.calls == [plan.operations[0].operation_id]


def test_result_requires_exact_status_and_mutation_semantics() -> None:
    safe_plan = _plan(MutationClass.SAFE_READ)
    unknown = WaveOperationResult(
        operation_id=safe_plan.operations[0].operation_id,
        status=OperationStatus.UNKNOWN_REQUIRES_RECONCILIATION,
        attempt_count=1,
        retry_safe=False,
        unknown_requires_reconciliation=True,
        evidence={},
        error_kind="unknown_provider_outcome",
    )
    with pytest.raises(ValueError, match="safe-read"):
        WaveResult.build(
            plan=safe_plan,
            status=WaveStatus.UNKNOWN_REQUIRES_RECONCILIATION,
            operations=(unknown,),
        )

    succeeded = WaveOperationResult(
        operation_id=safe_plan.operations[0].operation_id,
        status=OperationStatus.SUCCEEDED,
        attempt_count=1,
        retry_safe=False,
        unknown_requires_reconciliation=False,
        evidence={},
    )
    with pytest.raises(ValidationError, match="failed result"):
        payload = {
            "schema_name": "video-manager.wave-result",
            "schema_version": 1,
            "plan_self_digest": safe_plan.self_digest,
            "project": safe_plan.project.model_dump(mode="json"),
            "source_snapshot_id": safe_plan.source_snapshot_id,
            "operation_set_digest": safe_plan.operation_set_digest,
            "status": "failed",
            "operations": [succeeded.model_dump(mode="json")],
        }
        payload["self_digest"] = object_sha256(payload)
        WaveResult.model_validate_json(json.dumps(payload))


def test_result_requires_exact_ordered_plan_coverage() -> None:
    plan = _plan(MutationClass.SAFE_READ, MutationClass.SAFE_READ)
    operations = tuple(
        WaveOperationResult(
            operation_id=operation.operation_id,
            status=OperationStatus.SUCCEEDED,
            attempt_count=1,
            retry_safe=False,
            unknown_requires_reconciliation=False,
            evidence={},
        )
        for operation in plan.operations
    )
    result = WaveResult.build(plan=plan, status=WaveStatus.SUCCEEDED, operations=operations)
    result.assert_matches(plan)

    payload = result.model_dump(mode="json")
    payload["operations"] = list(reversed(payload["operations"]))
    payload_without_digest = dict(payload)
    payload_without_digest.pop("self_digest")
    payload["self_digest"] = object_sha256(payload_without_digest)
    tampered = WaveResult.model_validate_json(json.dumps(payload))
    with pytest.raises(ValueError, match="exact ordered"):
        tampered.assert_matches(plan)


def _unknown_result(plan: WavePlan) -> WaveResult:
    unknown = WaveOperationResult(
        operation_id=plan.operations[0].operation_id,
        status=OperationStatus.UNKNOWN_REQUIRES_RECONCILIATION,
        attempt_count=1,
        retry_safe=False,
        unknown_requires_reconciliation=True,
        evidence={},
        error_kind="unknown_provider_outcome",
    )
    return WaveResult.build(
        plan=plan,
        status=WaveStatus.UNKNOWN_REQUIRES_RECONCILIATION,
        operations=(unknown,),
    )


class _ReconciliationAdapter:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def reconcile(self, operation: WaveOperation) -> dict[str, object]:
        self.calls.append(operation.operation_id)
        return {"remote_identity": f"remote-{operation.sequence}", "matched_expected_delta": True}


def test_reconciliation_request_and_result_bind_exact_unknown_operations(tmp_path: Path) -> None:
    plan = _plan(MutationClass.AMBIGUOUS_MUTATION)
    result = _unknown_result(plan)
    request = WaveReconciliationRequest.build(plan=plan, result=result)
    adapter = _ReconciliationAdapter()
    output = tmp_path / "reconciliation-result.json"

    reconciliation = WaveEngine().reconcile(
        plan=plan,
        result=result,
        request=request,
        adapter=adapter,
        output_path=output,
    )

    assert adapter.calls == [plan.operations[0].operation_id]
    assert reconciliation.operations[0].status is OperationStatus.RECONCILED
    assert reconciliation.operations[0].evidence["matched_expected_delta"] is True
    assert output.is_file()
    reconciliation.assert_matches(request)

    with pytest.raises(ValueError, match="already exists"):
        WaveEngine().reconcile(
            plan=plan,
            result=result,
            request=request,
            adapter=adapter,
            output_path=output,
        )


def test_reconciliation_request_rejects_non_digest_operation_ids() -> None:
    plan = _plan(MutationClass.AMBIGUOUS_MUTATION)
    result = _unknown_result(plan)
    request = WaveReconciliationRequest.build(plan=plan, result=result)
    payload = request.model_dump(mode="json")
    payload["operation_ids"] = ["not-a-digest"]
    payload_without_digest = dict(payload)
    payload_without_digest.pop("self_digest")
    payload["self_digest"] = object_sha256(payload_without_digest)
    with pytest.raises(ValidationError, match="SHA-256"):
        WaveReconciliationRequest.model_validate_json(json.dumps(payload))


def test_wave_models_source_plan_apply_intent_and_operation_result_guards() -> None:
    src = _source()
    plan = _plan(MutationClass.SAFE_READ)

    with pytest.raises(ValidationError, match="non-empty normalized string"):
        ProjectBinding(project_key="  legendary-poet ", community_id=235216998, owner_id=-235216998)
    for bad_path in ("/abs/path.json", "../up.json", "a\\b.json", "."):
        with pytest.raises(ValidationError, match="exact normalized relative file path"):
            EvidenceArtifact(path=bad_path, sha256="a" * 64)

    src_py = src.model_dump()
    with pytest.raises(ValidationError, match="policy_version must be a non-empty"):
        WaveSourceEvidence(**{**src_py, "policy_version": " v1 "})
    with pytest.raises(ValidationError, match="unique and sorted"):
        WaveSourceEvidence(**{**src_py, "artifacts": (src.artifacts[0], src.artifacts[0])})
    with pytest.raises(ValidationError, match="self_digest mismatch"):
        WaveSourceEvidence(**{**src_py, "self_digest": "f" * 64})

    with pytest.raises(ValidationError, match="order_key must be a non-empty"):
        WaveOperationSpec(order_key=" 001 ", operation_kind="op", mutation_class=MutationClass.SAFE_READ, payload={})

    intent = WaveApplyIntent.build(
        source=src,
        source_path="source.json",
        source_file_sha256="1" * 64,
        plan=plan,
        plan_path="plan.json",
        plan_file_sha256="2" * 64,
        enable_provider_writes=False,
    )
    intent_json = intent.model_dump(mode="json")
    with pytest.raises(ValidationError, match="exact normalized relative file paths"):
        WaveApplyIntent(**{**intent_json, "source_path": "/abs.json"})
    with pytest.raises(ValidationError, match="paths must differ"):
        WaveApplyIntent(**{**intent_json, "plan_path": "source.json"})
    with pytest.raises(ValidationError, match="apply intent self_digest mismatch"):
        WaveApplyIntent(**{**intent_json, "self_digest": "f" * 64})

    for field_patch, msg in (
        ({"plan_self_digest": "f" * 64}, "apply intent plan digest differs"),
        (
            {"confirm_project": ProjectBinding.model_construct(project_key="other", community_id=1, owner_id=-1)},
            "project confirmation differs",
        ),
        ({"confirm_source_snapshot_id": "f" * 64}, "source snapshot differs"),
        ({"confirm_operation_count": 99}, "operation count differs"),
        ({"confirm_operation_set_digest": "f" * 64}, "operation set differs"),
    ):
        with pytest.raises(ValueError, match=msg):
            intent.model_copy(update=field_patch).assert_matches(plan, src)

    for res_kwargs, msg in (
        (
            {
                "operation_id": "a" * 64,
                "status": OperationStatus.UNKNOWN_REQUIRES_RECONCILIATION,
                "attempt_count": 1,
                "retry_safe": True,
                "unknown_requires_reconciliation": True,
                "evidence": {},
            },
            "one-attempt, non-retry-safe, and flagged",
        ),
        (
            {
                "operation_id": "a" * 64,
                "status": OperationStatus.SUCCEEDED,
                "attempt_count": 1,
                "retry_safe": False,
                "unknown_requires_reconciliation": True,
                "evidence": {},
            },
            "only unknown operation results may require reconciliation",
        ),
        (
            {
                "operation_id": "a" * 64,
                "status": OperationStatus.NOT_ATTEMPTED,
                "attempt_count": 1,
                "retry_safe": False,
                "unknown_requires_reconciliation": False,
                "evidence": {},
            },
            "zero attempts and cannot be retry-safe",
        ),
        (
            {
                "operation_id": "a" * 64,
                "status": OperationStatus.SUCCEEDED,
                "attempt_count": 0,
                "retry_safe": False,
                "unknown_requires_reconciliation": False,
                "evidence": {},
            },
            "attempted operation result must have exactly one attempt",
        ),
    ):
        with pytest.raises(ValidationError, match=msg):
            WaveOperationResult(**res_kwargs)  # type: ignore[arg-type]
