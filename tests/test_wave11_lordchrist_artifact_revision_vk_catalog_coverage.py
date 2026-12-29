from __future__ import annotations

import copy
import hashlib
import io
import json
import runpy
import sys
import urllib.error
import urllib.request
import zipfile
from datetime import UTC, date, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import ValidationError

from tests import test_lordchrist_outcome_artifact as artifact_ref
from tests import test_telegram_historical_revision as revision_ref
from tests.test_vk_catalog import _audit, _video
from video_channel_manager import telegram_historical_revision as historical
from video_channel_manager import telegram_lordchrist_outcome_artifact as outcome_artifact
from video_channel_manager.application.catalog_identity import (
    CatalogIdentityEvidence,
    calculate_catalog_identity_digest,
)
from video_channel_manager.domain.enums import PlatformName
from video_channel_manager.platforms.vk import catalog as vk_catalog
from video_channel_manager.platforms.vk.publishing import render_vk_publication
from video_channel_manager.telegram_historical_bundle import HistoricalSourceShardV1
from video_channel_manager.telegram_historical_editorial import (
    HistoricalImagePlan,
    HistoricalPost,
    HistoricalSource,
)
from video_channel_manager.telegram_state import DispatchEnvelope

ROOT = Path(__file__).resolve().parents[1]


def _proof_args() -> tuple[DispatchEnvelope, dict[str, Any], dict[str, Any], dict[str, Any]]:
    return artifact_ref.source_proof_payloads()


def test_lordchrist_artifact_guards_and_proof_validation(monkeypatch: pytest.MonkeyPatch) -> None:
    dispatch, run_payload, jobs_payload, artifacts_payload = _proof_args()

    assert (
        outcome_artifact._NoRedirect().redirect_request(None, None, 302, "Found", {}, "https://storage.test/x") is None
    )
    assert outcome_artifact._require_https_url("https://api.github.test/v1") == "https://api.github.test/v1"
    with pytest.raises(ValueError, match="safe HTTPS URL"):
        outcome_artifact._safe_github_json("http://api.github.test/v1", token="t")
    with pytest.raises(ValueError, match="allowed size"):
        outcome_artifact._bounded_read(artifact_ref.BytesResponse(b"four"), max_bytes=3)

    for run_id, attempt in (("0", "1"), ("01", "1"), ("1", "-1"), ("run", "1")):
        with pytest.raises(ValueError, match="positive integer"):
            outcome_artifact.artifact_name(run_id, attempt)

    for jobs in (
        {},
        {"jobs": None},
        {"jobs": [None, {"steps": None}, {"steps": [None]}]},
        {"jobs": [{"steps": [{"name": "Wanted"}, {"name": "Wanted"}]}]},
    ):
        with pytest.raises(ValueError, match=r"jobs list|unique Lordchrist source step"):
            outcome_artifact._single_named_step(jobs, "Wanted")

    proof_cases = (
        ({"run_attempt": "not-an-int"}, {}, "run attempt differs"),
        ({"head_branch": "feature"}, {}, "not executed from main"),
        ({"status": "in_progress"}, {}, "not completed"),
        ({"conclusion": "success"}, {}, "already succeeded"),
        ({"path": ".github/workflows/other.yml@refs/heads/main"}, {}, "not the Lordchrist provider workflow"),
        ({"event": "workflow_dispatch"}, {}, "event differs"),
        ({}, {"workflow_run_id": "99999"}, "dispatch run id differs"),
        ({}, {"workflow_run_attempt": "8"}, "dispatch attempt differs"),
        ({}, {"publication_id": "lordchrist-other"}, "dispatch publication differs"),
        ({"head_sha": "f" * 40}, {}, "head SHA differs"),
    )
    for run_patch, dispatch_patch, message in proof_cases:
        with pytest.raises(ValueError, match=message):
            outcome_artifact.prove_lordchrist_provider_outcome_artifact(
                run_payload={**run_payload, **run_patch},
                jobs_payload=jobs_payload,
                artifacts_payload=artifacts_payload,
                dispatch=dispatch.model_copy(update=dispatch_patch),
                source_run_id="12345",
                source_run_attempt="1",
                requested_publication_id=dispatch.publication_id,
            )

    manual_dispatch = dispatch.model_copy(update={"dispatch_mode": "manual"})
    manual_run = {**run_payload, "event": "workflow_dispatch"}
    manual_proof = outcome_artifact.prove_lordchrist_provider_outcome_artifact(
        run_payload=manual_run,
        jobs_payload=jobs_payload,
        artifacts_payload=artifacts_payload,
        dispatch=manual_dispatch,
        source_run_id="12345",
        source_run_attempt="1",
        requested_publication_id=dispatch.publication_id,
        now=datetime(2026, 9, 6, 12, 0, tzinfo=UTC),
    )
    assert manual_proof.event == "workflow_dispatch"

    with pytest.raises(ValueError, match="positive integer"):
        outcome_artifact.prove_lordchrist_provider_outcome_artifact(
            run_payload=run_payload,
            jobs_payload=jobs_payload,
            artifacts_payload=artifacts_payload,
            dispatch=dispatch,
            source_run_id="0",
            source_run_attempt="1",
            requested_publication_id=dispatch.publication_id,
        )
    with pytest.raises(ValueError, match="timezone-aware"):
        outcome_artifact.prove_lordchrist_provider_outcome_artifact(
            run_payload=run_payload,
            jobs_payload=jobs_payload,
            artifacts_payload=artifacts_payload,
            dispatch=dispatch,
            source_run_id="12345",
            source_run_attempt="1",
            requested_publication_id=dispatch.publication_id,
            now=datetime(2026, 9, 6, 12, 0),
        )

    broken_job_payloads = [{"jobs": "not-a-list"}]
    broken_job_payloads.extend(
        {"jobs": [{"steps": [step for step in jobs_payload["jobs"][0]["steps"] if step["name"] != name]}]}
        for name in (
            outcome_artifact.PERSIST_STEP,
            outcome_artifact.SEND_STEP,
            outcome_artifact.ARCHIVE_STEP,
            outcome_artifact.FINAL_STATE_STEP,
        )
    )
    for broken_jobs in broken_job_payloads:
        with pytest.raises(ValueError, match=r"jobs list|unique Lordchrist source step"):
            outcome_artifact.prove_lordchrist_provider_outcome_artifact(
                run_payload=run_payload,
                jobs_payload=broken_jobs,
                artifacts_payload=artifacts_payload,
                dispatch=dispatch,
                source_run_id="12345",
                source_run_attempt="1",
                requested_publication_id=dispatch.publication_id,
            )

    with pytest.raises(ValueError, match="no artifacts list"):
        outcome_artifact.prove_lordchrist_provider_outcome_artifact(
            run_payload=run_payload,
            jobs_payload=jobs_payload,
            artifacts_payload={"artifacts": None},
            dispatch=dispatch,
            source_run_id="12345",
            source_run_attempt="1",
            requested_publication_id=dispatch.publication_id,
        )
    for artifact_list in ([], [None], [artifacts_payload["artifacts"][0]] * 2):
        with pytest.raises(ValueError, match="exactly one archived"):
            outcome_artifact.prove_lordchrist_provider_outcome_artifact(
                run_payload=run_payload,
                jobs_payload=jobs_payload,
                artifacts_payload={"artifacts": artifact_list},
                dispatch=dispatch,
                source_run_id="12345",
                source_run_attempt="1",
                requested_publication_id=dispatch.publication_id,
            )

    for patch, message in (
        ({"expired": True}, "has expired"),
        ({"id": "bad"}, "metadata is invalid"),
        ({"size_in_bytes": outcome_artifact.MAX_OUTCOME_ARCHIVE_BYTES + 1}, "metadata is invalid"),
        ({"digest": "sha256:bad"}, "no exact sha256"),
        ({"workflow_run": None}, "no workflow-run provenance"),
        ({"workflow_run": {"id": 999, "head_sha": dispatch.github_sha}}, "run id differs"),
        ({"workflow_run": {"id": 12345, "head_sha": "f" * 40}}, "head SHA differs"),
    ):
        artifacts = copy.deepcopy(artifacts_payload)
        artifacts["artifacts"][0].update(patch)
        with pytest.raises(ValueError, match=message):
            outcome_artifact.prove_lordchrist_provider_outcome_artifact(
                run_payload=run_payload,
                jobs_payload=jobs_payload,
                artifacts_payload=artifacts,
                dispatch=dispatch,
                source_run_id="12345",
                source_run_attempt="1",
                requested_publication_id=dispatch.publication_id,
            )

    assert (
        outcome_artifact.prove_lordchrist_provider_outcome_artifact(
            run_payload=run_payload,
            jobs_payload=jobs_payload,
            artifacts_payload=artifacts_payload,
            dispatch=dispatch,
            source_run_id="12345",
            source_run_attempt="1",
            requested_publication_id=dispatch.publication_id,
        ).artifact_id
        == 999
    )

    class _HttpErrorOpener:
        def __init__(self, error: urllib.error.HTTPError) -> None:
            self.error = error

        def open(self, request: urllib.request.Request, timeout: int) -> None:
            raise self.error

    for status, headers, message in (
        (403, {"Content-Type": "application/json"}, "HTTP 403"),
        (302, {}, "no location"),
    ):
        error = urllib.error.HTTPError("https://api.github.test/x", status, "failure", headers, io.BytesIO())
        with monkeypatch.context() as patch:
            patch.setattr(
                outcome_artifact.urllib.request,
                "build_opener",
                lambda *_handlers, current_error=error: _HttpErrorOpener(current_error),
            )
            with pytest.raises(RuntimeError, match=message):
                outcome_artifact._safe_github_bytes("https://api.github.test/x", token="t", max_bytes=10)

    class _RedirectingOpener:
        def open(self, request: urllib.request.Request, timeout: int) -> None:
            raise artifact_ref.redirect_error(request, "https://storage.test/outcome.zip")

    with monkeypatch.context() as patch:
        patch.setattr(outcome_artifact.urllib.request, "build_opener", lambda *_handlers: _RedirectingOpener())

        def storage_failure(request: urllib.request.Request, timeout: int) -> None:
            raise OSError("storage unavailable")

        patch.setattr(outcome_artifact.urllib.request, "urlopen", storage_failure)
        with pytest.raises(RuntimeError, match="artifact unavailable: OSError"):
            outcome_artifact._safe_github_bytes("https://api.github.test/x", token="t", max_bytes=10)

    with pytest.raises(ValueError, match="exact owner/repository"):
        outcome_artifact.fetch_lordchrist_provider_outcome_artifact_proof(
            api_url="https://api.github.test",
            repository="owner/../repository",
            token="t",
            dispatch=dispatch,
            source_run_id="12345",
            source_run_attempt="1",
            requested_publication_id=dispatch.publication_id,
        )

    archive = artifact_ref.archive_bytes()
    proof = artifact_ref.proof_for(archive)
    for repository, token, size, message in (
        ("owner/repo/extra", "t", len(archive), "exact owner/repository"),
        ("owner/repo", "  ", len(archive), "read credentials"),
        ("owner/repo", "t", outcome_artifact.MAX_OUTCOME_ARCHIVE_BYTES + 1, "unexpectedly large"),
    ):
        with pytest.raises(ValueError, match=message):
            outcome_artifact.download_verified_lordchrist_provider_outcome(
                api_url="https://api.github.test",
                repository=repository,
                token=token,
                proof=proof.model_copy(update={"artifact_size_in_bytes": size}),
            )


def test_lordchrist_artifact_remaining_archive_and_transport_failures(monkeypatch: pytest.MonkeyPatch) -> None:
    dispatch, run_payload, jobs_payload, artifacts_payload = _proof_args()
    failed_persist = copy.deepcopy(jobs_payload)
    failed_persist["jobs"][0]["steps"][0]["conclusion"] = "failure"
    with pytest.raises(ValueError, match="durable intent step was not successful"):
        outcome_artifact.prove_lordchrist_provider_outcome_artifact(
            run_payload=run_payload,
            jobs_payload=failed_persist,
            artifacts_payload=artifacts_payload,
            dispatch=dispatch,
            source_run_id="12345",
            source_run_attempt="1",
            requested_publication_id=dispatch.publication_id,
        )

    class _BytesOpener:
        def open(self, request: urllib.request.Request, timeout: int) -> artifact_ref.BytesResponse:
            assert timeout == 30
            return artifact_ref.BytesResponse(b"exact bytes")

    with monkeypatch.context() as patch:
        patch.setattr(outcome_artifact.urllib.request, "build_opener", lambda *_handlers: _BytesOpener())
        assert (
            outcome_artifact._safe_github_bytes("https://api.github.test/x", token="t", max_bytes=20) == b"exact bytes"
        )

    class _FailingOpener:
        def open(self, request: urllib.request.Request, timeout: int) -> None:
            raise OSError("connection reset")

    with monkeypatch.context() as patch:
        patch.setattr(outcome_artifact.urllib.request, "build_opener", lambda *_handlers: _FailingOpener())
        with pytest.raises(RuntimeError, match="artifact unavailable: OSError"):
            outcome_artifact._safe_github_bytes("https://api.github.test/x", token="t", max_bytes=20)

    broken_zip = b"not a zip file"
    with pytest.raises(ValueError, match="not a valid ZIP archive"):
        outcome_artifact.verify_lordchrist_provider_outcome_archive(broken_zip, artifact_ref.proof_for(broken_zip))

    oversized_buffer = io.BytesIO()
    with zipfile.ZipFile(oversized_buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(
            outcome_artifact.OUTCOME_FILENAME,
            b"x" * (outcome_artifact.MAX_OUTCOME_JSON_BYTES + 1),
        )
    oversized_zip = oversized_buffer.getvalue()
    with pytest.raises(ValueError, match="invalid size"):
        outcome_artifact.verify_lordchrist_provider_outcome_archive(
            oversized_zip,
            artifact_ref.proof_for(oversized_zip),
        )

    class _Member:
        filename = outcome_artifact.OUTCOME_FILENAME
        file_size = 2

        def is_dir(self) -> bool:
            return False

    class _TruncatedZip:
        def __enter__(self) -> _TruncatedZip:
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def infolist(self) -> list[_Member]:
            return [_Member()]

        def read(self, _member: _Member) -> bytes:
            return b"x"

    archive_bytes = b"synthetic archive"
    proof = artifact_ref.proof_for(archive_bytes)
    with monkeypatch.context() as patch:
        patch.setattr(outcome_artifact.zipfile, "ZipFile", lambda *_args, **_kwargs: _TruncatedZip())
        with pytest.raises(ValueError, match="size differs from ZIP metadata"):
            outcome_artifact.verify_lordchrist_provider_outcome_archive(archive_bytes, proof)


def test_lordchrist_artifact_cli_entrypoint_runs_without_network(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    dispatch, run_payload, jobs_payload, artifacts_payload = _proof_args()
    archive = artifact_ref.archive_bytes()
    artifacts_payload["artifacts"][0]["size_in_bytes"] = len(archive)
    artifacts_payload["artifacts"][0]["digest"] = "sha256:" + hashlib.sha256(archive).hexdigest()
    storage_url = "https://storage.test/outcome.zip"

    class _JsonResponse(io.BytesIO):
        def __enter__(self) -> _JsonResponse:
            return self

        def __exit__(self, *args: object) -> None:
            return None

    class _RedirectingOpener:
        def open(self, request: urllib.request.Request, timeout: int = 30) -> _JsonResponse:
            if request.full_url.endswith("/zip"):
                raise artifact_ref.redirect_error(request, storage_url)
            return fake_urlopen(request, timeout)

    def fake_urlopen(request: urllib.request.Request, timeout: int = 30) -> _JsonResponse:
        url = request.full_url
        if url.endswith("/runs/12345/attempts/1"):
            payload: object = run_payload
        elif "/jobs?" in url:
            payload = jobs_payload
        elif "/artifacts?" in url:
            payload = artifacts_payload
        elif url == storage_url:
            return _JsonResponse(archive)
        else:
            raise AssertionError(f"unexpected URL: {url}")
        return _JsonResponse(json.dumps(payload).encode("utf-8"))

    dispatch_path = tmp_path / "dispatch.json"
    dispatch_path.write_text("{}\n", encoding="utf-8")
    proof_path = tmp_path / "out" / "proof.json"
    outcome_path = tmp_path / "out" / "outcome.json"

    from video_channel_manager import telegram_state

    monkeypatch.setattr(telegram_state, "load_dispatch", lambda _path: dispatch)
    monkeypatch.setattr(
        telegram_state,
        "save_model",
        lambda path, model: Path(path).write_text(model.model_dump_json(indent=2) + "\n", encoding="utf-8"),
    )
    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(urllib.request, "build_opener", lambda *_handlers: _RedirectingOpener())
    monkeypatch.setenv("GITHUB_API_URL", "https://api.github.test")
    monkeypatch.setenv("GITHUB_REPOSITORY", "owner/repository")
    monkeypatch.setenv("GH_TOKEN", "gh-token")
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "lordchrist-outcome-artifact",
            "--dispatch",
            str(dispatch_path),
            "--source-run-id",
            "12345",
            "--source-run-attempt",
            "1",
            "--publication-id",
            dispatch.publication_id,
            "--proof-output",
            str(proof_path),
            "--outcome-output",
            str(outcome_path),
        ],
    )

    with pytest.raises(SystemExit) as raised:
        runpy.run_path(str(outcome_artifact.__file__), run_name="__main__")
    assert raised.value.code == 0
    assert proof_path.is_file()
    assert outcome_path.read_bytes() == artifact_ref.outcome_bytes()
    assert '"recovered": true' in capsys.readouterr().out


def _revision_inputs() -> tuple[
    historical.HistoricalRevisionPackageV1,
    dict[str, Any],
    dict[str, Any],
    list[dict[str, Any]],
    dict[str, Any],
    HistoricalPost,
    list[HistoricalSource],
]:
    package = historical.load_historical_revision_package(revision_ref.PACKAGE, repo_root=revision_ref.REPO_ROOT)
    original_loader = historical.load_historical_revision_git_blob_json
    post_raw = original_loader(revision_ref.REPO_ROOT, package.post, label="post")
    theology_raw = original_loader(revision_ref.REPO_ROOT, package.theology_profile, label="theology profile")
    shard_raw: list[dict[str, Any]] = []
    sources: list[HistoricalSource] = []
    for index, ref in enumerate(package.source_shards, start=1):
        shard_value = original_loader(revision_ref.REPO_ROOT, ref, label=f"source shard {index}")
        assert isinstance(shard_value, dict)
        shard_raw.append(shard_value)
        sources.extend(HistoricalSourceShardV1.model_validate(shard_value).sources)
    verification_raw = original_loader(revision_ref.REPO_ROOT, package.verification, label="topic verification")
    assert isinstance(post_raw, dict)
    assert isinstance(theology_raw, dict)
    assert isinstance(verification_raw, dict)
    post = HistoricalPost.model_validate(post_raw)
    return package, post_raw, theology_raw, shard_raw, verification_raw, post, sources


def _assert_preflight_rejected(
    monkeypatch: pytest.MonkeyPatch,
    package: historical.HistoricalRevisionPackageV1,
    overrides: dict[str, object],
    message: str,
) -> None:
    original_loader = historical.load_historical_revision_git_blob_json

    def fake_loader(repo_root: Path, ref: historical.HistoricalRevisionGitBlobRef, *, label: str) -> object:
        if label in overrides:
            return copy.deepcopy(overrides[label])
        return original_loader(repo_root, ref, label=label)

    with monkeypatch.context() as patch:
        patch.setattr(historical, "load_historical_revision_package", lambda *_args, **_kwargs: package)
        patch.setattr(historical, "load_historical_revision_git_blob_json", fake_loader)
        with pytest.raises(ValueError, match=message):
            historical.preflight_historical_revision(Path("unused.json"), repo_root=revision_ref.REPO_ROOT)


def test_historical_revision_schema_claim_verification_and_git_blob_guards(
    tmp_path: Path,
) -> None:
    package, _post_raw, _theology_raw, _shards, verification_raw, post, sources = _revision_inputs()
    package_raw = revision_ref._package_payload()

    media = copy.deepcopy(package_raw["editorial_media"][0])
    media["accepted_width"] = 10_000
    media["accepted_height"] = 1
    with pytest.raises(ValidationError, match="aspect ratio"):
        historical.HistoricalRevisionEditorialMedia.model_validate(media)

    duplicated_paths = copy.deepcopy(package_raw)
    duplicated_paths["source_shards"][0]["path"] = duplicated_paths["post"]["path"]
    with pytest.raises(ValidationError, match="Git blob paths must be unique"):
        historical.HistoricalRevisionPackageV1.model_validate(duplicated_paths)

    for field, message in (
        ("asset_id", "asset ids must be unique"),
        ("accepted_file_name", "filenames must be unique"),
        ("accepted_sha256", "byte identities must be unique"),
    ):
        duplicated_media = copy.deepcopy(package_raw)
        duplicated_media["editorial_media"][1][field] = duplicated_media["editorial_media"][0][field]
        with pytest.raises(ValidationError, match=message):
            historical.HistoricalRevisionPackageV1.model_validate(duplicated_media)

    missing_json = tmp_path / "missing.json"
    with pytest.raises(ValueError, match="invalid historical revision JSON"):
        historical._read_json(missing_json)
    missing_json.write_text("{bad", encoding="utf-8")
    with pytest.raises(ValueError, match="invalid historical revision JSON"):
        historical._read_json(missing_json)

    with pytest.raises(ValueError, match="repository-relative"):
        historical._resolve_repo_path(tmp_path, tmp_path / "absolute.json")
    with pytest.raises(ValueError, match="escapes repository root"):
        historical._resolve_repo_path(tmp_path, "../outside.json")
    assert historical._resolve_repo_path(tmp_path, ".") == tmp_path.resolve()

    missing_ref = historical.HistoricalRevisionGitBlobRef(path="absent-blob.json", git_blob_sha="0" * 40)
    with pytest.raises(ValueError, match="missing historical revision sample"):
        historical.load_historical_revision_git_blob_json(tmp_path, missing_ref, label="sample")
    corrupt = tmp_path / "corrupt.json"
    corrupt.write_bytes(b"{")
    corrupt_ref = historical.HistoricalRevisionGitBlobRef(
        path="corrupt.json",
        git_blob_sha=historical._git_blob(b"{"),
    )
    with pytest.raises(ValueError, match="invalid historical revision sample JSON"):
        historical.load_historical_revision_git_blob_json(tmp_path, corrupt_ref, label="sample")
    valid = tmp_path / "valid.json"
    valid.write_text('{"ok": true}', encoding="utf-8")
    valid_bytes = valid.read_bytes()
    valid_ref = historical.HistoricalRevisionGitBlobRef(
        path="valid.json",
        git_blob_sha=historical._git_blob(valid_bytes),
    )
    assert historical.load_historical_revision_git_blob_json(tmp_path, valid_ref, label="sample") == {"ok": True}

    shard_paths = tuple(ref.path for ref in package.source_shards)
    valid_verification = copy.deepcopy(verification_raw)
    historical.validate_historical_topic_verification(
        valid_verification,
        publication_id=package.publication_id,
        checked_on=package.checked_on,
        shard_paths=shard_paths,
    )
    verification_cases = (
        ([], "must be an object"),
        ({**verification_raw, "publication_id": "other"}, "header differs"),
        ({**verification_raw, "checked_on": "2026-09-09"}, "newer than its binding authority"),
        ({**verification_raw, "reviewed_document_urls": True}, "URL counts are invalid"),
        ({**verification_raw, "reviewed_document_urls": 0}, "URL counts do not reconcile"),
        ({**verification_raw, "source_shards": "not-a-list"}, "source_shards are invalid"),
        ({**verification_raw, "source_shards": ["unbound/shard.json"]}, "unbound source shard"),
    )
    for value, message in verification_cases:
        with pytest.raises(ValueError, match=message):
            historical.validate_historical_topic_verification(
                value,
                publication_id=package.publication_id,
                checked_on=package.checked_on,
                shard_paths=shard_paths,
            )

    by_id = {source.source_id: source for source in sources}
    unknown_claim = post.claims[0].model_copy(update={"source_ids": ("unknown-source",)})
    unknown_post = post.model_copy(
        update={"claims": (unknown_claim, *post.claims[1:])},
    )
    with pytest.raises(ValueError, match="uses unknown sources"):
        historical.validate_historical_claim_evidence(unknown_post, tuple(sources))

    quote_claim = next(claim for claim in post.claims if claim.direct_quote)
    unbound_quote = quote_claim.model_copy(update={"quoted_fragment_source_id": "not-bound"})
    quote_post = post.model_copy(
        update={
            "claims": tuple(unbound_quote if claim.claim_id == quote_claim.claim_id else claim for claim in post.claims)
        },
    )
    with pytest.raises(ValueError, match="no bound quoted source"):
        historical.validate_historical_claim_evidence(quote_post, tuple(sources))

    quote_source_id = quote_claim.quoted_fragment_source_id
    assert quote_source_id is not None
    non_a_sources = [
        source.model_copy(update={"grade": "B+"}) if source.source_id == quote_source_id else source
        for source in sources
    ]
    quote_only_post = post.model_copy(update={"claims": (quote_claim,)})
    with pytest.raises(ValueError, match="lacks grade-A primary/archive evidence"):
        historical.validate_historical_claim_evidence(quote_only_post, tuple(non_a_sources))

    fact_claim = next(claim for claim in post.claims if claim.voice == "historical_fact" and not claim.direct_quote)
    one_source_claim = fact_claim.model_copy(update={"source_ids": (fact_claim.source_ids[0],)})
    one_source_post = post.model_copy(
        update={
            "claims": tuple(
                one_source_claim if claim.claim_id == fact_claim.claim_id else claim for claim in post.claims
            )
        },
    )
    with pytest.raises(ValueError, match="requires two evidence groups"):
        historical.validate_historical_claim_evidence(one_source_post, tuple(sources))

    no_a_source_ids = ("src-spurgeon-autobiography", "src-cambridge-spurgeon-downgrade")
    no_a_claim = fact_claim.model_copy(update={"source_ids": no_a_source_ids})
    no_a_post = post.model_copy(update={"claims": (no_a_claim,)})
    no_a_sources = [
        source.model_copy(update={"grade": "B+"}) if source.source_id in no_a_source_ids else source
        for source in sources
    ]
    assert by_id[no_a_source_ids[0]].independence_group != by_id[no_a_source_ids[1]].independence_group
    with pytest.raises(ValueError, match="requires grade-A evidence"):
        historical.validate_historical_claim_evidence(no_a_post, tuple(no_a_sources))

    editorial_claim = next(claim for claim in post.claims if claim.voice == "editorial_evaluation")
    no_scripture_review = post.theology_review.model_copy(update={"scripture_refs": ()})
    no_scripture_claim = editorial_claim.model_copy(update={"source_ids": (editorial_claim.source_ids[0],)})
    no_scripture_post = post.model_copy(
        update={
            "theology_review": no_scripture_review,
            "claims": tuple(
                no_scripture_claim if claim.claim_id == editorial_claim.claim_id else claim for claim in post.claims
            ),
        },
    )
    with pytest.raises(ValueError, match="requires Scripture references"):
        historical.validate_historical_claim_evidence(no_scripture_post, tuple(sources))


def test_historical_revision_preflight_failure_paths_and_cli_entrypoint(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    package, post_raw, theology_raw, shard_raw, verification_raw, post, sources = _revision_inputs()

    bad_publication = copy.deepcopy(post_raw)
    bad_publication["publication_id"] = "lordchrist-history-other-revision-v3"
    _assert_preflight_rejected(monkeypatch, package, {"post": bad_publication}, "publication id differs")

    image = HistoricalImagePlan(
        asset_id="img-probe-history",
        source_id=sources[0].source_id,
        source_page_url=sources[0].url,
        depicts="A documented historical person in an editorially reviewed scene.",
        purpose="A valid image payload to exercise the legacy image boundary.",
        rights_basis="The rights holder granted written permission for editorial use.",
        license_label="permission",
        attribution_text="Archive collection, consulted 2026.",
        checked_on=date(2026, 9, 1),
    )
    post_with_image = copy.deepcopy(post_raw)
    post_with_image["images"] = [image.model_dump(mode="json")]
    _assert_preflight_rejected(monkeypatch, package, {"post": post_with_image}, r"HistoricalPost.images")

    future_theology = copy.deepcopy(theology_raw)
    future_theology["checked_on"] = "2026-09-09"
    _assert_preflight_rejected(monkeypatch, package, {"theology profile": future_theology}, "newer than the package")

    future_shard = copy.deepcopy(shard_raw[0])
    future_shard["checked_on"] = "2026-09-09"
    _assert_preflight_rejected(monkeypatch, package, {"source shard 1": future_shard}, "source shard is newer")

    duplicate_ids_shard = copy.deepcopy(shard_raw[0])
    _assert_preflight_rejected(
        monkeypatch,
        package,
        {"source shard 1": duplicate_ids_shard, "source shard 2": duplicate_ids_shard},
        "source ids must be unique across bound shards",
    )

    duplicate_urls_shard = copy.deepcopy(shard_raw[1])
    duplicate_urls_shard["sources"][0]["url"] = shard_raw[0]["sources"][0]["url"]
    _assert_preflight_rejected(
        monkeypatch,
        package,
        {"source shard 2": duplicate_urls_shard},
        "source URLs must be unique across bound shards",
    )

    verification_header = copy.deepcopy(verification_raw)
    verification_header["provider_write_performed"] = True
    _assert_preflight_rejected(
        monkeypatch,
        package,
        {"topic verification": verification_header},
        "header differs",
    )

    monkeypatch.setattr(
        sys,
        "argv",
        [
            "historical-revision",
            str(revision_ref.PACKAGE),
            "--repo-root",
            str(revision_ref.REPO_ROOT),
        ],
    )
    with pytest.raises(SystemExit) as raised:
        runpy.run_path(str(historical.__file__), run_name="__main__")
    assert raised.value.code == 0
    assert '"status": "PASS"' in capsys.readouterr().out
    assert post.publication_id == package.publication_id


def _catalog_fixture(
    *,
    source_description: str = "О стихотворении.",
    source_videos: list[str] | None = None,
    include_collection: bool = True,
) -> tuple[Any, Any]:
    video_ids = source_videos or ["yt-1"]
    source = _audit(
        PlatformName.YOUTUBE,
        "youtube-channel",
        [
            _video(PlatformName.YOUTUBE, "youtube-channel", video_id, "Берёза — Сергей Есенин", source_description)
            for video_id in video_ids
        ],
        collection_id="playlist-esenin" if include_collection else None,
        collection_title="Сергей Есенин" if include_collection else None,
        member_ids=video_ids if include_collection else None,
    )
    target = _audit(
        PlatformName.VK,
        "235216998",
        [_video(PlatformName.VK, "235216998", "-235216998_1", "Старое название", "Старое описание")],
    )
    return source, target


def _catalog_plan() -> dict[str, Any]:
    source, target = _catalog_fixture()
    return vk_catalog.build_vk_catalog_plan(
        source,
        target,
        reviewed_mappings={"yt-1": "-235216998_1"},
        approved_collection_creates={"playlist-esenin"},
    )


def _rehash_plan(plan: dict[str, Any]) -> dict[str, Any]:
    plan["plan_sha256"] = vk_catalog.calculate_vk_catalog_plan_sha256(plan)
    return plan


def test_vk_catalog_mapping_identity_and_operation_validation_guards(monkeypatch: pytest.MonkeyPatch) -> None:
    source, target = _catalog_fixture(source_videos=["yt-a", "yt-b"], include_collection=False)
    target_id = target.videos[0].ref.remote_id

    for mapping, message in (
        ({"missing": target_id}, "unknown source video"),
        ({"yt-a": "-235216998_999"}, "unknown target video"),
        ({"yt-a": target_id, "yt-b": target_id}, "reuse target video"),
    ):
        with pytest.raises(ValueError, match=message):
            vk_catalog._validated_reviewed_mappings(source, target, mapping)

    comparison = SimpleNamespace(
        matches=[
            SimpleNamespace(source_ref=source.videos[0].ref, target_ref=target.videos[0].ref),
            SimpleNamespace(source_ref=source.videos[1].ref, target_ref=target.videos[0].ref),
        ],
        conflicts=[],
        missing_on_target=[],
    )
    monkeypatch.setattr(vk_catalog, "compare_audit_packages", lambda *_args, **_kwargs: comparison)
    mapping, review = vk_catalog._build_mapping(source, target, {"yt-a": target_id})
    assert mapping == {"yt-a": target_id}
    assert review == [{"kind": "target_video_reused", "source_video_id": "yt-b", "target_video_id": target_id}]

    conflict = SimpleNamespace(
        reason="ambiguous",
        source_refs=[source.videos[0].ref, source.videos[1].ref],
        target_refs=[target.videos[0].ref],
    )
    missing = SimpleNamespace(ref=source.videos[0].ref, title=source.videos[0].title)
    monkeypatch.setattr(
        vk_catalog,
        "compare_audit_packages",
        lambda *_args, **_kwargs: SimpleNamespace(matches=[], conflicts=[conflict], missing_on_target=[missing]),
    )
    mapping, review = vk_catalog._build_mapping(source, target, {})
    assert mapping == {}
    assert {item["kind"] for item in review} == {"video_identity_conflict", "source_video_not_mapped"}


def test_vk_catalog_plan_validator_schema_evidence_and_operation_failures() -> None:
    base = _catalog_plan()
    pre_digest_cases = (
        ({"schema_name": "other"}, "Unexpected VK catalog plan schema"),
        ({"schema_version": 99}, "Unsupported VK catalog plan version"),
        ({"target_community_id": True}, "positive integer"),
        ({"project_key": "unregistered"}, "registered project"),
        ({"target_community_id": 60_805_374}, "exact provider targets"),
        ({"target_video_ids_sha256": "bad"}, "target_video_ids_sha256 must contain"),
        ({"initial_catalog_state_sha256": "bad"}, "initial_catalog_state_sha256 must contain"),
        ({"catalog_identity_sha256": "sha256:" + "0" * 64}, "bare SHA-256"),
        ({"plan_sha256": "sha256:" + "0" * 64}, "self-digest"),
    )
    for patch, message in pre_digest_cases:
        changed = {**copy.deepcopy(base), **patch}
        with pytest.raises(ValueError, match=message):
            vk_catalog.validate_vk_catalog_plan(changed)

    for field, value, message in (
        ("source_snapshot_id", "other-source", "source snapshot mismatch"),
        ("target_snapshot_id", "other-target", "target snapshot mismatch"),
        ("reviewed_collection_mappings", {"other": "77"}, "Reviewed collection mappings"),
        ("approved_collection_creates", [], "Approved collection creates"),
    ):
        changed = copy.deepcopy(base)
        changed[field] = value
        with pytest.raises(ValueError, match=message):
            vk_catalog.validate_vk_catalog_plan(_rehash_plan(changed))

    identity_mismatch = copy.deepcopy(base)
    identity_mismatch["catalog_identity_sha256"] = "f" * 64
    with pytest.raises(ValueError, match="catalog identity digest mismatch"):
        vk_catalog.validate_vk_catalog_plan(_rehash_plan(identity_mismatch))

    identity_dump = copy.deepcopy(base["catalog_identity"])
    identity_dump["project_key"] = "lord-god-strength"
    identity = CatalogIdentityEvidence.model_validate(identity_dump)
    identity = identity.model_copy(update={"digest": calculate_catalog_identity_digest(identity)})
    project_mismatch = copy.deepcopy(base)
    project_mismatch["catalog_identity"] = identity.model_dump(mode="json")
    project_mismatch["catalog_identity_sha256"] = identity.digest
    with pytest.raises(ValueError, match="Catalog identity project mismatch"):
        vk_catalog.validate_vk_catalog_plan(_rehash_plan(project_mismatch))

    for section in ("album_operations", "placement_operations", "text_operations"):
        changed = copy.deepcopy(base)
        changed[section] = None
        with pytest.raises(ValueError, match=f"{section} must be a list"):
            vk_catalog.validate_vk_catalog_plan(_rehash_plan(changed))

    invalid_operation = copy.deepcopy(base)
    invalid_operation["text_operations"] = [None]
    with pytest.raises(ValueError, match="Invalid operation in text_operations"):
        vk_catalog.validate_vk_catalog_plan(_rehash_plan(invalid_operation))

    duplicate_id = copy.deepcopy(base)
    duplicate_id["text_operations"][0]["operation_id"] = duplicate_id["album_operations"][0]["operation_id"]
    with pytest.raises(ValueError, match="Duplicate operation IDs"):
        vk_catalog.validate_vk_catalog_plan(_rehash_plan(duplicate_id))

    operation_cases = (
        ("album_operations", lambda plan: plan["album_operations"].clear(), "Album operations do not exactly match"),
        (
            "placement_operations",
            lambda plan: plan["placement_operations"][0].update({"source_collection_id": "unresolved"}),
            "unresolved collection identity",
        ),
        (
            "placement_operations",
            lambda plan: plan["placement_operations"][0].update({"target_collection_id": "wrong"}),
            "target collection does not match",
        ),
        (
            "placement_operations",
            lambda plan: plan["placement_operations"][0].update({"catalog_identity_digest": "bad"}),
            "Placement operation catalog identity digest mismatch",
        ),
        (
            "placement_operations",
            lambda plan: plan["placement_operations"].clear(),
            "do not match semantic membership delta",
        ),
        (
            "album_operations",
            lambda plan: plan["album_operations"][0].update({"catalog_identity_digest": "bad"}),
            "Album operation catalog identity digest mismatch",
        ),
    )
    for _section, mutate, message in operation_cases:
        changed = copy.deepcopy(base)
        mutate(changed)
        with pytest.raises(ValueError, match=message):
            vk_catalog.validate_vk_catalog_plan(_rehash_plan(changed))

    text_project = copy.deepcopy(base)
    text_project["text_operations"][0]["project_key"] = "lord-god-strength"
    with pytest.raises(ValueError, match="Text operation project mismatch"):
        vk_catalog.validate_vk_catalog_plan(_rehash_plan(text_project))

    text_hash = copy.deepcopy(base)
    text_hash["text_operations"][0]["after_title_sha256"] = "bad"
    with pytest.raises(ValueError, match="Text hash mismatch"):
        vk_catalog.validate_vk_catalog_plan(_rehash_plan(text_hash))


def test_vk_catalog_builder_system_collections_editorial_holds_and_noop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ref = SimpleNamespace(remote_id="collection-id")
    assert vk_catalog._is_system_collection(SimpleNamespace(metadata={}, privacy_status="system", ref=ref))
    assert vk_catalog._is_system_collection(
        SimpleNamespace(metadata={}, privacy_status="public", ref=SimpleNamespace(remote_id="-1"))
    )
    assert vk_catalog._is_system_collection(SimpleNamespace(metadata={"id": -1}, privacy_status="public", ref=ref))
    assert vk_catalog._is_system_collection(
        SimpleNamespace(metadata={"is_system": True}, privacy_status="public", ref=ref)
    )
    assert not vk_catalog._is_system_collection(SimpleNamespace(metadata={}, privacy_status="public", ref=ref))

    source_bad, target = _catalog_fixture(
        source_description="<b>неподдерживаемая разметка</b>", include_collection=False
    )
    hold = vk_catalog.build_vk_catalog_plan(
        source_bad,
        target,
        reviewed_mappings={"yt-1": target.videos[0].ref.remote_id},
    )
    assert hold["text_operations"] == []
    assert hold["review_only"][0]["kind"] == "description_requires_editorial_review"

    source, _unused_target = _catalog_fixture(include_collection=False)
    publication = render_vk_publication(
        source.videos[0].title,
        source.videos[0].description,
        project_key="legendary-poet",
    )
    target_matching = _audit(
        PlatformName.VK,
        "235216998",
        [
            _video(
                PlatformName.VK,
                "235216998",
                "-235216998_1",
                publication.title,
                publication.description,
            )
        ],
    )
    no_op = vk_catalog.build_vk_catalog_plan(
        source,
        target_matching,
        reviewed_mappings={"yt-1": "-235216998_1"},
    )
    assert no_op["text_operations"] == []

    wrong_source = _audit(
        PlatformName.VK,
        "235216998",
        [_video(PlatformName.VK, "235216998", "-235216998_2", "title", "description")],
    )
    with pytest.raises(ValueError, match="source must be a YouTube"):
        vk_catalog.build_vk_catalog_plan(wrong_source, target)
    wrong_target = _audit(
        PlatformName.YOUTUBE,
        "youtube-other",
        [_video(PlatformName.YOUTUBE, "youtube-other", "yt-target", "title", "description")],
    )
    with pytest.raises(ValueError, match="target must be a VK"):
        vk_catalog.build_vk_catalog_plan(source, wrong_target)

    source_with_collection, target_with_video = _catalog_fixture()
    mapped_decision = SimpleNamespace(
        source_ref=source_with_collection.collections[0].ref,
        decision="mapped",
        title_drift=False,
        unmapped_source_video_ids=(),
        target_ref=None,
    )
    malformed_evidence = SimpleNamespace(
        decisions=[mapped_decision],
        digest="bare-digest",
        reviewed_collection_mappings={},
        approved_collection_creates=[],
        model_dump=lambda **_kwargs: {},
    )
    with monkeypatch.context() as patch:
        patch.setattr(vk_catalog, "build_catalog_identity_evidence", lambda *_args, **_kwargs: malformed_evidence)
        with pytest.raises(ValueError, match="Mapped catalog identity decision has no target collection"):
            vk_catalog.build_vk_catalog_plan(source_with_collection, target_with_video)

    duplicated_membership_source = source_with_collection.model_copy(
        update={"memberships": (source_with_collection.memberships[0], source_with_collection.memberships[0])}
    )
    duplicate_membership_plan = vk_catalog.build_vk_catalog_plan(
        duplicated_membership_source,
        target_with_video,
        reviewed_mappings={"yt-1": "-235216998_1"},
        approved_collection_creates={"playlist-esenin"},
    )
    assert len(duplicate_membership_plan["placement_operations"]) == 1


def test_vk_catalog_builder_flags_unmapped_collection_members(monkeypatch: pytest.MonkeyPatch) -> None:
    source, target = _catalog_fixture(source_videos=["yt-1", "yt-unmapped"], include_collection=True)
    comparison = SimpleNamespace(
        matches=[SimpleNamespace(source_ref=source.videos[0].ref, target_ref=target.videos[0].ref)],
        conflicts=[],
        missing_on_target=[SimpleNamespace(ref=source.videos[1].ref, title=source.videos[1].title)],
    )
    monkeypatch.setattr(vk_catalog, "compare_audit_packages", lambda *_args, **_kwargs: comparison)
    plan = vk_catalog.build_vk_catalog_plan(
        source,
        target,
        reviewed_mappings={"yt-1": "-235216998_1"},
        approved_collection_creates={"playlist-esenin"},
    )
    assert any(
        item["kind"] == "collection_contains_unmapped_source_videos" and item["source_video_ids"] == ["yt-unmapped"]
        for item in plan["review_only"]
    )
    assert len(plan["placement_operations"]) == 1
