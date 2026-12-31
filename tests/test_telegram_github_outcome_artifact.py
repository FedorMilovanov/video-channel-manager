from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

import video_channel_manager.telegram_github_outcome_artifact as outcome_artifact
from video_channel_manager.telegram_github_outcome_artifact import (
    PROVIDER_WORKFLOWS,
    artifact_name,
    fetch_provider_outcome_artifact_proof,
    prove_provider_outcome_artifact,
    validate_recovered_outcome,
)
from video_channel_manager.telegram_multichannel_outcome import GenericProviderOutcome
from video_channel_manager.telegram_multichannel_state import GenericDispatchEnvelope
from video_channel_manager.telegram_multichannel_transport import GenericTargetProof

RUN_ID = "31260000001"
ATTEMPT = "1"
PUBLICATION_ID = "svodka-provider-outcome-recovery-test"
HEAD_SHA = "1" * 40
WORKFLOW_SHA = "2" * 40
PAYLOAD_SHA = "sha256:" + "3" * 64
PROFILE_SHA = "sha256:" + "4" * 64
RELEASE_SHA = "sha256:" + "5" * 64
ARTIFACT_SHA = "sha256:" + "6" * 64
NOW = datetime(2026, 8, 8, 12, 0, tzinfo=UTC)


def _dispatch(*, mode: str = "manual") -> GenericDispatchEnvelope:
    target = GenericTargetProof(
        schema_name="video-channel-manager.telegram-generic-target-proof",
        schema_version=1,
        project_key="svodka",
        channel_username="@deep_info_life",
        profile_sha256=PROFILE_SHA,
        bot_id=8716602202,
        bot_username="preaching_mp3_bot",
        chat_id=-1003527567039,
        chat_username="deep_info_life",
        chat_title="СВОДКА",
        chat_type="channel",
        member_status="administrator",
        can_post_messages=True,
        checked_at_utc=NOW,
    )
    return GenericDispatchEnvelope(
        schema_name="video-channel-manager.telegram-generic-dispatch",
        schema_version=1,
        release_digest=RELEASE_SHA,
        release_id="svodka-pilot-2026-08",
        project_key="svodka",
        channel_username="@deep_info_life",
        profile_sha256=PROFILE_SHA,
        publication_id=PUBLICATION_ID,
        sequence=1,
        provider_payload_sha256=PAYLOAD_SHA,
        intent_id="intent-provider-outcome-test",
        dispatch_mode=mode,
        workflow_run_id=RUN_ID,
        workflow_run_attempt=ATTEMPT,
        github_sha=HEAD_SHA,
        github_workflow_sha=WORKFLOW_SHA,
        target=target,
        prepared_at_utc=NOW,
    )


def _run(
    path: str,
    event: str,
    *,
    head_sha: str = HEAD_SHA,
    conclusion: str = "failure",
) -> dict[str, Any]:
    return {
        "run_attempt": 1,
        "head_branch": "main",
        "head_sha": head_sha,
        "status": "completed",
        "conclusion": conclusion,
        "path": f"{path}@main",
        "event": event,
    }


def _jobs(path: str, *, final_conclusion: str = "failure") -> dict[str, Any]:
    contract = PROVIDER_WORKFLOWS[path]
    return {
        "jobs": [
            {
                "steps": [
                    {"name": contract.persist_step, "conclusion": "success"},
                    {"name": contract.send_step, "conclusion": "success"},
                    {"name": contract.archive_step, "conclusion": "success"},
                    {"name": contract.final_state_step, "conclusion": final_conclusion},
                ]
            }
        ]
    }


def _artifacts(*, expired: bool = False, duplicates: int = 1) -> dict[str, Any]:
    artifact = {
        "id": 991,
        "name": artifact_name(RUN_ID, ATTEMPT),
        "expired": expired,
        "digest": ARTIFACT_SHA,
        "size_in_bytes": 512,
        "workflow_run": {"id": int(RUN_ID), "head_sha": HEAD_SHA},
    }
    return {"artifacts": [dict(artifact) for _ in range(duplicates)]}


@pytest.mark.parametrize(
    ("workflow_path", "event", "mode"),
    [
        (".github/workflows/svodka-canary.yml", "workflow_dispatch", "manual"),
        (".github/workflows/svodka-scheduled-publisher.yml", "schedule", "scheduled"),
        (".github/workflows/svodka-scheduled-publisher.yml", "workflow_dispatch", "scheduled"),
    ],
)
def test_provider_outcome_artifact_proof_accepts_exact_svodka_source_run(
    workflow_path: str,
    event: str,
    mode: str,
) -> None:
    proof = prove_provider_outcome_artifact(
        run_payload=_run(workflow_path, event),
        jobs_payload=_jobs(workflow_path),
        artifacts_payload=_artifacts(),
        dispatch=_dispatch(mode=mode),
        source_run_id=RUN_ID,
        source_run_attempt=ATTEMPT,
        requested_publication_id=PUBLICATION_ID,
        now=NOW,
    )

    assert proof.workflow_path == workflow_path
    assert proof.event == event
    assert proof.head_sha == HEAD_SHA
    assert proof.artifact_name == artifact_name(RUN_ID, ATTEMPT)
    assert proof.artifact_digest == ARTIFACT_SHA
    assert proof.send_step_conclusion == "success"
    assert proof.archive_step_conclusion == "success"
    assert proof.final_state_step_conclusion == "failure"


def test_fetch_proof_uses_exact_attempt_run_metadata_endpoint(monkeypatch: pytest.MonkeyPatch) -> None:
    path = ".github/workflows/svodka-canary.yml"
    seen_urls: list[str] = []

    def fake_github_json(url: str, *, token: str) -> dict[str, Any]:
        assert token == "test-token"
        seen_urls.append(url)
        if url.endswith(f"/actions/runs/{RUN_ID}/attempts/{ATTEMPT}"):
            return _run(path, "workflow_dispatch")
        if url.endswith(f"/actions/runs/{RUN_ID}/attempts/{ATTEMPT}/jobs?per_page=100"):
            return _jobs(path)
        if f"/actions/runs/{RUN_ID}/artifacts?" in url:
            return _artifacts()
        raise AssertionError(f"unexpected GitHub URL: {url}")

    monkeypatch.setattr(outcome_artifact, "_safe_github_json", fake_github_json)
    proof = fetch_provider_outcome_artifact_proof(
        api_url="https://api.github.test",
        repository="owner/repository",
        token="test-token",
        dispatch=_dispatch(),
        source_run_id=RUN_ID,
        source_run_attempt=ATTEMPT,
        requested_publication_id=PUBLICATION_ID,
    )

    assert proof.source_run_attempt == ATTEMPT
    assert seen_urls[0].endswith(f"/actions/runs/{RUN_ID}/attempts/{ATTEMPT}")
    assert not any(url.endswith(f"/actions/runs/{RUN_ID}") for url in seen_urls)


def test_provider_outcome_artifact_proof_rejects_already_successful_state_persistence() -> None:
    path = ".github/workflows/svodka-canary.yml"
    with pytest.raises(ValueError, match="already succeeded"):
        prove_provider_outcome_artifact(
            run_payload=_run(path, "workflow_dispatch"),
            jobs_payload=_jobs(path, final_conclusion="success"),
            artifacts_payload=_artifacts(),
            dispatch=_dispatch(),
            source_run_id=RUN_ID,
            source_run_attempt=ATTEMPT,
            requested_publication_id=PUBLICATION_ID,
            now=NOW,
        )


def test_provider_outcome_artifact_proof_rejects_successful_source_run() -> None:
    path = ".github/workflows/svodka-canary.yml"
    with pytest.raises(ValueError, match="run already succeeded"):
        prove_provider_outcome_artifact(
            run_payload=_run(path, "workflow_dispatch", conclusion="success"),
            jobs_payload=_jobs(path),
            artifacts_payload=_artifacts(),
            dispatch=_dispatch(),
            source_run_id=RUN_ID,
            source_run_attempt=ATTEMPT,
            requested_publication_id=PUBLICATION_ID,
            now=NOW,
        )


@pytest.mark.parametrize(
    ("run_payload", "artifacts_payload", "message"),
    [
        (
            _run(".github/workflows/svodka-canary.yml", "schedule"),
            _artifacts(),
            "event does not match",
        ),
        (
            _run(".github/workflows/svodka-scheduled-publisher.yml", "push"),
            _artifacts(),
            "event does not match",
        ),
        (
            _run(".github/workflows/svodka-canary.yml", "workflow_dispatch", head_sha="9" * 40),
            _artifacts(),
            "head SHA differs",
        ),
        (
            _run(".github/workflows/svodka-canary.yml", "workflow_dispatch"),
            _artifacts(expired=True),
            "has expired",
        ),
        (
            _run(".github/workflows/svodka-canary.yml", "workflow_dispatch"),
            _artifacts(duplicates=2),
            "exactly one archived",
        ),
    ],
)
def test_provider_outcome_artifact_proof_rejects_inexact_provenance(
    run_payload: dict[str, Any],
    artifacts_payload: dict[str, Any],
    message: str,
) -> None:
    path = str(run_payload["path"]).split("@", 1)[0]
    with pytest.raises(ValueError, match=message):
        prove_provider_outcome_artifact(
            run_payload=run_payload,
            jobs_payload=_jobs(path),
            artifacts_payload=artifacts_payload,
            dispatch=_dispatch(mode="scheduled" if path.endswith("svodka-scheduled-publisher.yml") else "manual"),
            source_run_id=RUN_ID,
            source_run_attempt=ATTEMPT,
            requested_publication_id=PUBLICATION_ID,
            now=NOW,
        )


def test_recovered_outcome_must_match_persisted_dispatch_exactly() -> None:
    dispatch = _dispatch()
    outcome = GenericProviderOutcome(
        schema_name="video-channel-manager.telegram-generic-provider-outcome",
        schema_version=1,
        publication_id=PUBLICATION_ID,
        provider_payload_sha256=PAYLOAD_SHA,
        provider_effect="may_exist",
        retryable=False,
        error="provider response was ambiguous",
        receipt=None,
    )

    validate_recovered_outcome(dispatch, outcome, requested_publication_id=PUBLICATION_ID)

    wrong_payload = outcome.model_copy(update={"provider_payload_sha256": "sha256:" + "7" * 64})
    with pytest.raises(ValueError, match="payload digest differs"):
        validate_recovered_outcome(dispatch, wrong_payload, requested_publication_id=PUBLICATION_ID)

    with pytest.raises(ValueError, match="differs from recovery request"):
        validate_recovered_outcome(dispatch, outcome, requested_publication_id="svodka-other-publication")

    wrong_pub = outcome.model_copy(update={"publication_id": "svodka-different-publication"})
    with pytest.raises(ValueError, match="publication differs from persisted dispatch"):
        validate_recovered_outcome(dispatch, wrong_pub, requested_publication_id=PUBLICATION_ID)


def test_svodka_outcome_artifact_cli_prove_fetch_and_validate_roundtrip(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import hashlib
    import io
    import sys
    import zipfile

    dispatch = _dispatch()
    dispatch_path = tmp_path / "dispatch.json"
    dispatch_path.write_text(dispatch.model_dump_json(indent=2) + "\n", encoding="utf-8")

    outcome = GenericProviderOutcome(
        schema_name="video-channel-manager.telegram-generic-provider-outcome",
        schema_version=1,
        publication_id=PUBLICATION_ID,
        provider_payload_sha256=PAYLOAD_SHA,
        provider_effect="may_exist",
        retryable=False,
        error="ambiguous response",
        receipt=None,
    )
    outcome_raw = (outcome.model_dump_json(indent=2) + "\n").encode("utf-8")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("svodka-outcome.json", outcome_raw)
    archive = buf.getvalue()
    archive_digest = "sha256:" + hashlib.sha256(archive).hexdigest()

    def fake_json(url: str, *, token: str) -> dict[str, Any]:
        assert token == "gh-token"
        if url.endswith(f"/runs/{RUN_ID}/attempts/{ATTEMPT}"):
            return _run(".github/workflows/svodka-canary.yml", "workflow_dispatch")
        if "/jobs?" in url:
            return _jobs(".github/workflows/svodka-canary.yml")
        if "/artifacts?" in url:
            payload = _artifacts()
            payload["artifacts"][0]["digest"] = archive_digest
            payload["artifacts"][0]["size_in_bytes"] = len(archive)
            return payload
        raise AssertionError(f"unexpected url: {url}")

    monkeypatch.setattr(outcome_artifact, "_safe_github_json", fake_json)
    monkeypatch.setattr(outcome_artifact, "_safe_github_bytes", lambda url, *, token, max_bytes: archive)
    monkeypatch.setenv("GITHUB_API_URL", "https://api.github.test")
    monkeypatch.setenv("GITHUB_REPOSITORY", "owner/repo")
    monkeypatch.setenv("GH_TOKEN", "gh-token")

    proof_path = tmp_path / "proof.json"
    out_path = tmp_path / "recovered-outcome.json"

    monkeypatch.setattr(
        sys,
        "argv",
        [
            "svodka-outcome-artifact",
            "prove",
            "--dispatch",
            str(dispatch_path),
            "--source-run-id",
            RUN_ID,
            "--source-run-attempt",
            ATTEMPT,
            "--publication-id",
            PUBLICATION_ID,
            "--proof-output",
            str(proof_path),
        ],
    )
    assert outcome_artifact.main() == 0
    assert proof_path.is_file()

    monkeypatch.setattr(
        sys,
        "argv",
        [
            "svodka-outcome-artifact",
            "fetch",
            "--proof",
            str(proof_path),
            "--outcome-output",
            str(out_path),
        ],
    )
    assert outcome_artifact.main() == 0
    assert out_path.read_bytes() == outcome_raw

    monkeypatch.setattr(
        sys,
        "argv",
        [
            "svodka-outcome-artifact",
            "validate",
            "--dispatch",
            str(dispatch_path),
            "--outcome",
            str(out_path),
            "--publication-id",
            PUBLICATION_ID,
        ],
    )
    assert outcome_artifact.main() == 0


def test_svodka_outcome_artifact_http_json_and_validation_guards(monkeypatch: pytest.MonkeyPatch) -> None:
    import io

    with pytest.raises(ValueError, match="exact owner/repository"):
        fetch_provider_outcome_artifact_proof(
            api_url="https://api.github.test",
            repository="../bad",
            token="tok",
            dispatch=_dispatch(),
            source_run_id=RUN_ID,
            source_run_attempt=ATTEMPT,
            requested_publication_id=PUBLICATION_ID,
        )
    with pytest.raises(ValueError, match="read credentials"):
        fetch_provider_outcome_artifact_proof(
            api_url="https://api.github.test",
            repository="owner/repo",
            token="  ",
            dispatch=_dispatch(),
            source_run_id=RUN_ID,
            source_run_attempt=ATTEMPT,
            requested_publication_id=PUBLICATION_ID,
        )

    class _JsonResp(io.BytesIO):
        def __enter__(self) -> "_JsonResp":
            return self

        def __exit__(self, *args: object) -> None:
            return None

    class _JsonOpener:
        def __init__(self, payload: bytes | None) -> None:
            self.payload = payload

        def open(self, req: object, timeout: int = 30) -> _JsonResp:
            if self.payload is None:
                raise OSError("network down")
            return _JsonResp(self.payload)

    monkeypatch.setattr(outcome_artifact.urllib.request, "build_opener", lambda *_: _JsonOpener(b'{"ok": true}'))
    assert outcome_artifact._safe_github_json("https://api.github.test/x", token="t") == {"ok": True}
    monkeypatch.setattr(outcome_artifact.urllib.request, "build_opener", lambda *_: _JsonOpener(b"[1, 2]"))
    with pytest.raises(RuntimeError, match="non-object response"):
        outcome_artifact._safe_github_json("https://api.github.test/x", token="t")
    monkeypatch.setattr(outcome_artifact.urllib.request, "build_opener", lambda *_: _JsonOpener(None))
    with pytest.raises(RuntimeError, match="proof unavailable"):
        outcome_artifact._safe_github_json("https://api.github.test/x", token="t")


def _valid_proof_request() -> dict[str, Any]:
    return {
        "run_payload": _run(".github/workflows/svodka-canary.yml", "workflow_dispatch"),
        "jobs_payload": _jobs(".github/workflows/svodka-canary.yml"),
        "artifacts_payload": _artifacts(),
        "dispatch": _dispatch(),
        "source_run_id": RUN_ID,
        "source_run_attempt": ATTEMPT,
        "requested_publication_id": PUBLICATION_ID,
        "now": NOW,
    }


def _prove_with_overrides(**overrides: Any) -> object:
    request = _valid_proof_request()
    request.update(overrides)
    return prove_provider_outcome_artifact(**request)


@pytest.mark.parametrize("value", ["", "0", "00", "01", "-1", "+1", "1.0", " 1"])
def test_artifact_identifiers_must_be_canonical_positive_integers(value: str) -> None:
    with pytest.raises(ValueError, match="must be a positive integer"):
        outcome_artifact._positive_integer(value, field_name="run_id")
    with pytest.raises(ValueError, match="must be a positive integer"):
        artifact_name(value, ATTEMPT)


def test_proof_step_lookup_rejects_missing_ambiguous_and_malformed_job_shapes() -> None:
    with pytest.raises(ValueError, match="has no jobs list"):
        outcome_artifact._single_named_step({}, "Persist")

    assert (
        outcome_artifact._single_named_step(
            {"jobs": [None, {"steps": None}, {"steps": [{"name": "Persist", "conclusion": "success"}]}]},
            "Persist",
        )["conclusion"]
        == "success"
    )

    with pytest.raises(ValueError, match="cannot prove unique source step"):
        outcome_artifact._single_named_step(
            {"jobs": [{"steps": [{"name": "Persist"}, {"name": "Persist"}]}]}, "Persist"
        )


def test_proof_rejects_each_run_and_dispatch_identity_mismatch() -> None:
    cases: list[tuple[dict[str, Any], dict[str, Any], str]] = []
    run = _run(".github/workflows/svodka-canary.yml", "workflow_dispatch")
    run["run_attempt"] = "invalid"
    cases.append(({"run_payload": run}, {}, "run attempt differs"))

    for field, value, message in (
        ("head_branch", "feature", "not executed from main"),
        ("status", "in_progress", "not completed"),
        ("path", ".github/workflows/unknown.yml@main", "not a recognized"),
        ("event", "push", "event does not match"),
    ):
        payload = _run(".github/workflows/svodka-canary.yml", "workflow_dispatch")
        payload[field] = value
        cases.append(({"run_payload": payload}, {}, message))

    dispatch_changes = (
        ({"workflow_run_id": "31260000002"}, "run id differs"),
        ({"workflow_run_attempt": "2"}, "run attempt differs"),
        ({"publication_id": "svodka-other-publication"}, "publication differs"),
        ({"github_sha": "9" * 40}, "head SHA differs"),
    )
    for update, message in dispatch_changes:
        cases.append(({}, {"dispatch": _dispatch().model_copy(update=update)}, message))

    for request_changes, replacements, message in cases:
        kwargs = _valid_proof_request()
        kwargs.update(request_changes)
        kwargs.update(replacements)
        with pytest.raises(ValueError, match=message):
            prove_provider_outcome_artifact(**kwargs)


def test_proof_requires_successful_persist_send_and_archive_steps() -> None:
    path = ".github/workflows/svodka-canary.yml"
    contract = PROVIDER_WORKFLOWS[path]
    for step_name, message in (
        (contract.persist_step, "durable intent step was not successful"),
        (contract.send_step, "provider send step was not executed"),
        (contract.archive_step, "artifact was not archived successfully"),
    ):
        jobs = _jobs(path)
        jobs["jobs"][0]["steps"] = [
            {**step, "conclusion": "failure" if step["name"] == step_name else step["conclusion"]}
            for step in jobs["jobs"][0]["steps"]
        ]
        with pytest.raises(ValueError, match=message):
            _prove_with_overrides(jobs_payload=jobs)

    with pytest.raises(ValueError, match="final state-persistence step already succeeded"):
        _prove_with_overrides(jobs_payload=_jobs(path, final_conclusion="success"))


def test_proof_rejects_malformed_or_unbound_artifact_metadata() -> None:
    cases: list[tuple[dict[str, Any], str]] = [
        ({"artifacts_payload": {}}, "no artifacts list"),
        ({"artifacts_payload": {"artifacts": [None]}}, "exactly one archived"),
    ]
    for field, value, message in (
        ("id", "not-an-id", "metadata is invalid"),
        ("size_in_bytes", "not-a-size", "metadata is invalid"),
        ("id", 0, "metadata is invalid"),
        ("size_in_bytes", 0, "metadata is invalid"),
        ("size_in_bytes", outcome_artifact.MAX_OUTCOME_ARCHIVE_BYTES + 1, "unexpectedly large"),
        ("digest", "sha256:bad", "no exact sha256 digest"),
        ("workflow_run", None, "no workflow-run provenance"),
    ):
        artifact = _artifacts()["artifacts"][0]
        artifact[field] = value
        cases.append(({"artifacts_payload": {"artifacts": [artifact]}}, message))

    for field, value, message in (
        ("id", 31260000002, "run id differs"),
        ("head_sha", "9" * 40, "head SHA differs"),
    ):
        artifact = _artifacts()["artifacts"][0]
        artifact["workflow_run"][field] = value
        cases.append(({"artifacts_payload": {"artifacts": [artifact]}}, message))

    for overrides, message in cases:
        with pytest.raises(ValueError, match=message):
            _prove_with_overrides(**overrides)

    with pytest.raises(ValueError, match="timezone-aware"):
        _prove_with_overrides(now=datetime(2026, 8, 8, 12, 0))


def test_artifact_byte_transport_fails_closed_on_http_errors_redirects_and_oversize(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import io
    import urllib.error
    import urllib.request

    class _Response:
        def __init__(self, payload: bytes) -> None:
            self.payload = payload

        def __enter__(self) -> _Response:
            return self

        def __exit__(self, *_args: object) -> None:
            return None

        def read(self, size: int = -1) -> bytes:
            return self.payload if size < 0 else self.payload[:size]

    assert outcome_artifact._bounded_read(_Response(b"abc"), max_bytes=3) == b"abc"
    with pytest.raises(ValueError, match="exceeds the allowed size"):
        outcome_artifact._bounded_read(_Response(b"abcd"), max_bytes=3)

    class _Opener:
        def __init__(self, failure: BaseException) -> None:
            self.failure = failure

        def open(self, request: urllib.request.Request, timeout: int) -> _Response:
            assert timeout == 30
            raise self.failure

    def run_with(failure: BaseException, *, storage_failure: BaseException | None = None) -> None:
        monkeypatch.setattr(
            outcome_artifact.urllib.request,
            "build_opener",
            lambda *_handlers: _Opener(failure),
        )
        if storage_failure is None:
            monkeypatch.setattr(
                outcome_artifact.urllib.request,
                "urlopen",
                lambda *_args, **_kwargs: _Response(b"ok"),
            )
        else:

            def fail_storage(*_args: object, **_kwargs: object) -> _Response:
                raise storage_failure

            monkeypatch.setattr(outcome_artifact.urllib.request, "urlopen", fail_storage)

    failure = urllib.error.HTTPError("https://api.github.test/a", 403, "Forbidden", {}, io.BytesIO())
    run_with(failure)
    with pytest.raises(RuntimeError, match="HTTP 403"):
        outcome_artifact._safe_github_bytes("https://api.github.test/a", token="t", max_bytes=10)

    failure = urllib.error.HTTPError("https://api.github.test/a", 302, "Found", {}, io.BytesIO())
    run_with(failure)
    with pytest.raises(RuntimeError, match="redirect has no location"):
        outcome_artifact._safe_github_bytes("https://api.github.test/a", token="t", max_bytes=10)

    failure = urllib.error.HTTPError(
        "https://api.github.test/a", 302, "Found", {"Location": "http://evil.test/file"}, io.BytesIO()
    )
    run_with(failure)
    with pytest.raises(ValueError, match="redirect is not a safe HTTPS URL"):
        outcome_artifact._safe_github_bytes("https://api.github.test/a", token="t", max_bytes=10)

    run_with(OSError("API transport failed"))
    with pytest.raises(RuntimeError, match="OSError"):
        outcome_artifact._safe_github_bytes("https://api.github.test/a", token="t", max_bytes=10)

    failure = urllib.error.HTTPError(
        "https://api.github.test/a",
        302,
        "Found",
        {"Location": "https://storage.test/file"},
        io.BytesIO(),
    )
    run_with(failure, storage_failure=OSError("storage unavailable"))
    with pytest.raises(RuntimeError, match="artifact unavailable: OSError"):
        outcome_artifact._safe_github_bytes("https://api.github.test/a", token="t", max_bytes=10)


def _test_archive(payload: bytes = b"{}", *, filename: str = "svodka-outcome.json") -> bytes:
    import io
    import zipfile

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(filename, payload)
    return buffer.getvalue()


def _proof_for_test_archive(archive: bytes) -> Any:
    import hashlib

    proof = _prove_with_overrides()
    return proof.model_copy(
        update={
            "artifact_size_in_bytes": len(archive),
            "artifact_digest": "sha256:" + hashlib.sha256(archive).hexdigest(),
        }
    )


def test_archive_verification_rejects_bad_zip_empty_or_oversized_payloads() -> None:
    import io
    import zipfile

    bad_zip = b"not a zip"
    with pytest.raises(ValueError, match="not a valid ZIP"):
        outcome_artifact.verify_provider_outcome_archive(bad_zip, _proof_for_test_archive(bad_zip))

    empty = _test_archive(b"")
    with pytest.raises(ValueError, match="invalid size"):
        outcome_artifact.verify_provider_outcome_archive(empty, _proof_for_test_archive(empty))

    oversized_payload = b"x" * (outcome_artifact.MAX_OUTCOME_JSON_BYTES + 1)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("svodka-outcome.json", oversized_payload)
    oversized = buffer.getvalue()
    with pytest.raises(ValueError, match="invalid size"):
        outcome_artifact.verify_provider_outcome_archive(oversized, _proof_for_test_archive(oversized))

    invalid_utf8 = _test_archive(b"\xff")
    with pytest.raises(ValueError, match="valid outcome JSON"):
        outcome_artifact.verify_provider_outcome_archive(invalid_utf8, _proof_for_test_archive(invalid_utf8))


def test_download_rejects_oversized_proofs_before_contacting_github(tmp_path: Path) -> None:
    archive = _test_archive()
    oversized_proof = _proof_for_test_archive(archive).model_copy(
        update={"artifact_size_in_bytes": outcome_artifact.MAX_OUTCOME_ARCHIVE_BYTES + 1}
    )
    with pytest.raises(ValueError, match="unexpectedly large"):
        outcome_artifact.download_verified_provider_outcome(
            api_url="https://api.github.test",
            repository="owner/repository",
            token="token",
            proof=oversized_proof,
            output=tmp_path / "outcome.json",
        )


def test_byte_transport_accepts_direct_download_and_no_redirect_handler_blocks_redirects(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import urllib.request

    class _Response:
        def __enter__(self) -> _Response:
            return self

        def __exit__(self, *_args: object) -> None:
            return None

        def read(self, size: int = -1) -> bytes:
            return b"direct" if size < 0 else b"direct"[:size]

    class _Opener:
        def open(self, _request: urllib.request.Request, *, timeout: int) -> _Response:
            assert timeout == 30
            return _Response()

    monkeypatch.setattr(outcome_artifact.urllib.request, "build_opener", lambda *_handlers: _Opener())
    assert outcome_artifact._safe_github_bytes("https://api.github.test/a", token="t", max_bytes=20) == b"direct"
    assert (
        outcome_artifact._NoRedirect().redirect_request(
            urllib.request.Request("https://api.github.test/a"),
            None,
            302,
            "Found",
            {},
            "https://storage.test/file",
        )
        is None
    )


def test_download_requires_nonblank_token_before_transport(tmp_path: Path) -> None:
    archive = _test_archive()
    with pytest.raises(ValueError, match="read credentials"):
        outcome_artifact.download_verified_provider_outcome(
            api_url="https://api.github.test",
            repository="owner/repository",
            token="  ",
            proof=_proof_for_test_archive(archive),
            output=tmp_path / "outcome.json",
        )


def test_archive_rejects_json_size_disagreement_with_zip_metadata(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import hashlib
    import zipfile

    class _Member:
        filename = "svodka-outcome.json"
        file_size = 3

        @staticmethod
        def is_dir() -> bool:
            return False

    class _Archive:
        def __enter__(self) -> _Archive:
            return self

        def __exit__(self, *_args: object) -> None:
            return None

        @staticmethod
        def infolist() -> list[_Member]:
            return [_Member()]

        @staticmethod
        def read(_member: _Member) -> bytes:
            return b"{}"

    payload = b"archive"
    proof = _prove_with_overrides().model_copy(
        update={
            "artifact_size_in_bytes": len(payload),
            "artifact_digest": "sha256:" + hashlib.sha256(payload).hexdigest(),
        }
    )
    monkeypatch.setattr(outcome_artifact.zipfile, "ZipFile", lambda *_args, **_kwargs: _Archive())
    with pytest.raises(ValueError, match="JSON size differs"):
        outcome_artifact.verify_provider_outcome_archive(payload, proof)
    assert zipfile is outcome_artifact.zipfile


def test_main_rejects_an_unhandled_parser_command(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    dispatch_path = tmp_path / "dispatch.json"
    dispatch_path.write_text(_dispatch().model_dump_json(), encoding="utf-8")
    monkeypatch.setattr(
        outcome_artifact,
        "parser",
        lambda: SimpleNamespace(parse_args=lambda: SimpleNamespace(command="unknown", dispatch=dispatch_path)),
    )
    with pytest.raises(AssertionError, match="unhandled command: unknown"):
        outcome_artifact.main()


def test_module_entrypoint_exits_with_cli_status(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys) -> None:
    import runpy
    import sys

    dispatch_path = tmp_path / "dispatch.json"
    dispatch_path.write_text(_dispatch().model_dump_json(), encoding="utf-8")
    outcome = GenericProviderOutcome(
        schema_name="video-channel-manager.telegram-generic-provider-outcome",
        schema_version=1,
        publication_id=PUBLICATION_ID,
        provider_payload_sha256=PAYLOAD_SHA,
        provider_effect="may_exist",
        retryable=False,
        error="ambiguous response",
        receipt=None,
    )
    outcome_path = tmp_path / "outcome.json"
    outcome_path.write_text(outcome.model_dump_json(), encoding="utf-8")
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "telegram_github_outcome_artifact",
            "validate",
            "--dispatch",
            str(dispatch_path),
            "--outcome",
            str(outcome_path),
            "--publication-id",
            PUBLICATION_ID,
        ],
    )

    with pytest.raises(SystemExit) as raised:
        runpy.run_path(outcome_artifact.__file__, run_name="__main__")

    assert raised.value.code == 0
    assert '"valid": true' in capsys.readouterr().out


@pytest.mark.parametrize("invalid", [True, 1.0, "1"])
def test_proof_requires_typed_counters_and_metadata(invalid):
    request = _valid_proof_request()
    request["run_payload"]["run_attempt"] = invalid
    with pytest.raises(ValueError, match="run attempt differs"):
        prove_provider_outcome_artifact(**request)
    for field in ("id", "size_in_bytes", "expired"):
        request = _valid_proof_request()
        request["artifacts_payload"]["artifacts"][0][field] = invalid
        with pytest.raises(ValueError, match=r"metadata is invalid|expired"):
            prove_provider_outcome_artifact(**request)


def test_proof_response_rejects_duplicate_nested_json_keys(monkeypatch):
    import io

    class Opener:
        def open(self, *_args: Any, **_kwargs: Any) -> io.BytesIO:
            return io.BytesIO(b'{"artifacts":[{"expired":true,"expired":false}]}')

    monkeypatch.setattr(outcome_artifact.urllib.request, "build_opener", lambda *_: Opener())
    with pytest.raises(RuntimeError, match="proof unavailable"):
        outcome_artifact._safe_github_json("https://api.github.test/x", token="fixture")


def test_json_proof_rejects_redirect_instead_of_forwarding_github_token(monkeypatch: pytest.MonkeyPatch) -> None:
    import urllib.error

    requested: list[str] = []

    class RedirectOpener:
        def open(self, request: Any, timeout: int = 30) -> Any:
            requested.append(request.full_url)
            assert request.get_header("Authorization") == "Bearer fixture-only"
            raise urllib.error.HTTPError(
                request.full_url, 302, "redirect", {"Location": "https://other.invalid/"}, None
            )

    def build(*handlers: Any) -> RedirectOpener:
        assert len(handlers) == 2
        assert isinstance(handlers[0], outcome_artifact.urllib.request.ProxyHandler)
        assert isinstance(handlers[1], outcome_artifact._NoRedirect)
        assert handlers[1].redirect_request(None, None, 302, "redirect", {}, "https://other.invalid/") is None
        return RedirectOpener()

    monkeypatch.setattr(outcome_artifact.urllib.request, "build_opener", build)
    with pytest.raises(RuntimeError, match="proof unavailable"):
        outcome_artifact._safe_github_json("https://api.github.test/x", token="fixture-only")
    assert requested == ["https://api.github.test/x"]
