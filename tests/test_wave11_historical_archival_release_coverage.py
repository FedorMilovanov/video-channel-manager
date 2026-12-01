from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from tests import test_telegram_historical_archival_release as release_ref
from tests import test_telegram_historical_archival_revision as archival_revision_ref
from video_channel_manager import (
    telegram_historical_archival_release as archival_release,
    telegram_historical_archival_revision as archival_revision,
)
from video_channel_manager.telegram_historical_revision import HistoricalRevisionGitBlobRef

ROOT = Path(__file__).resolve().parents[1]


def _release_fixture() -> tuple[dict[str, Any], Any, Any, Path, dict[str, Any]]:
    release, queue, registry, profile_path, aux = release_ref._loaded()
    return release, queue, registry, profile_path, aux


def _write_json(path: Path, value: object) -> Path:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def test_archival_path_source_and_media_record_guards(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    non_object = tmp_path / "non-object.json"
    non_object.write_text("[]", encoding="utf-8")
    with pytest.raises(ValueError, match="must be a JSON object"):
        archival_release._read_json(non_object)

    with pytest.raises(ValueError, match="repository-relative"):
        archival_release._resolve(tmp_path, str(tmp_path / "absolute.json"))
    with pytest.raises(ValueError, match="escapes repository root"):
        archival_release._resolve(tmp_path, "../outside.json")
    assert archival_release._resolve(tmp_path, ".") == tmp_path.resolve()

    bound_file = tmp_path / "bound.bin"
    bound_bytes = b"exact git blob\n"
    bound_file.write_bytes(bound_bytes)
    binding = {"path": "bound.bin", "git_blob_sha": archival_release._git_blob(bound_bytes)}
    assert archival_release._bound_path(tmp_path, binding, label="test") == bound_file
    for bad_binding, message in (
        ({**binding, "extra": True}, "unexpected fields"),
        ({"path": "", "git_blob_sha": "0" * 40}, "binding is invalid"),
        ({"path": "absent.bin", "git_blob_sha": "0" * 40}, "is missing"),
        ({"path": "bound.bin", "git_blob_sha": "0" * 40}, "Git blob differs"),
    ):
        with pytest.raises(ValueError, match=message):
            archival_release._bound_path(tmp_path, bad_binding, label="test")

    release, _queue, registry, _profile_path, _aux = _release_fixture()
    publication_id = archival_release.EXPECTED_PUBLICATION_IDS[0]
    package = registry.packages[publication_id]
    assert archival_release._load_sources(ROOT, package)
    bad_source_ref = package.source_shards[0].model_copy(update={"git_blob_sha": "0" * 40})
    with pytest.raises(ValueError, match="source shard Git blob differs"):
        archival_release._load_sources(ROOT, package.model_copy(update={"source_shards": (bad_source_ref,)}))
    duplicate_ref = package.source_shards[0]
    with pytest.raises(ValueError, match="source ids are not unique"):
        archival_release._load_sources(
            ROOT, package.model_copy(update={"source_shards": (duplicate_ref, duplicate_ref)})
        )

    source_commit = str(release["media_source_commit"])
    record = dict(registry.media[publication_id][0])
    with pytest.raises(ValueError, match="unexpected fields"):
        archival_release._validate_media_record(ROOT, {**record, "extra": 1}, source_commit=source_commit)
    with pytest.raises(ValueError, match="JPEG/PNG only"):
        archival_release._validate_media_record(ROOT, {**record, "mime": "image/webp"}, source_commit=source_commit)
    with pytest.raises(ValueError, match="Git blob differs"):
        archival_release._validate_media_record(ROOT, {**record, "git_blob_sha": "0" * 40}, source_commit=source_commit)
    with pytest.raises(ValueError, match="byte identity differs"):
        archival_release._validate_media_record(
            ROOT, {**record, "byte_length": record["byte_length"] + 1}, source_commit=source_commit
        )
    with pytest.raises(ValueError, match="raw URL differs"):
        archival_release._validate_media_record(
            ROOT, {**record, "raw_url": "https://evil.example/image.jpg"}, source_commit=source_commit
        )

    def synthetic_record(data: bytes, *, mime: str, name: str) -> dict[str, Any]:
        relative = f"synthetic/{name}"
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return {
            **record,
            "path": relative,
            "git_blob_sha": archival_release._git_blob(data),
            "raw_url": (
                f"https://raw.githubusercontent.com/FedorMilovanov/video-channel-manager/{source_commit}/{relative}"
            ),
            "mime": mime,
            "byte_length": len(data),
            "sha256": archival_release._sha256(data),
        }

    with pytest.raises(ValueError, match="JPEG signature differs"):
        archival_release._validate_media_record(
            tmp_path,
            synthetic_record(b"not a JPEG", mime="image/jpeg", name="broken.jpg"),
            source_commit=source_commit,
        )
    with pytest.raises(ValueError, match="PNG signature differs"):
        archival_release._validate_media_record(
            tmp_path,
            synthetic_record(b"not a PNG", mime="image/png", name="broken.png"),
            source_commit=source_commit,
        )

    with monkeypatch.context() as patch:
        patch.setattr(archival_release, "urlparse", lambda _url: SimpleNamespace(scheme="http", hostname="evil"))
        with pytest.raises(ValueError, match=r"must use raw\.githubusercontent\.com over HTTPS"):
            archival_release._validate_media_record(ROOT, record, source_commit=source_commit)


def test_archival_release_payload_rejects_each_exact_policy_and_binding_mismatch(tmp_path: Path) -> None:
    raw = json.loads(release_ref.RELEASE_PATH.read_text(encoding="utf-8"))

    mutations = (
        (lambda value: value.update({"schema_name": "other"}), "not an archival historical live release"),
        (lambda value: value.update({"chat_id": 1}), "header/policy is invalid"),
        (lambda value: value.update({"publication_ids": []}), "exactly the eight remaining"),
        (lambda value: value.update({"scheduled_dates_moscow": []}), "dates differ"),
        (lambda value: value.update({"schedule": {"timezone": "UTC"}}), "schedule is invalid"),
        (lambda value: value.update({"media_source_commit": "bad"}), "source commit must be exact"),
        (lambda value: value.update({"external_canary_binding": None}), "external canary binding is invalid"),
        (
            lambda value: value["external_canary_binding"].update({"message_id": 1517}),
            "identity differs from message 1516",
        ),
        (lambda value: value.update({"revision_packages": None}), "requires exactly eight revision-package bindings"),
        (
            lambda value: value["revision_packages"][0].update({"extra": True}),
            "revision-package binding is invalid",
        ),
        (
            lambda value: value["revision_packages"][0].update({"publication_id": "other"}),
            "revision-package order differs",
        ),
    )
    for mutate, message in mutations:
        changed = copy.deepcopy(raw)
        mutate(changed)
        path = _write_json(tmp_path / "release.json", changed)
        with pytest.raises(ValueError, match=message):
            archival_release.load_archival_release(path, ROOT)

    wrong_profile = copy.deepcopy(raw)
    wrong_profile["profile"] = None
    with pytest.raises(ValueError, match="lacks exact profile/target bindings"):
        archival_release.load_archival_release(_write_json(tmp_path / "missing-profile.json", wrong_profile), ROOT)


def test_archival_release_loading_and_document_guard_paths(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    release, queue, registry, profile_path, aux = _release_fixture()
    package_bindings = json.loads(release_ref.RELEASE_PATH.read_text(encoding="utf-8"))["revision_packages"]
    payload = json.loads(release_ref.RELEASE_PATH.read_text(encoding="utf-8"))
    package_path = ROOT / package_bindings[0]["path"]

    wrong_preflight = SimpleNamespace(status="FAIL", publication_id=package_bindings[0]["publication_id"])
    with monkeypatch.context() as patch:
        patch.setattr(archival_release, "_bound_path", lambda *_args, **_kwargs: package_path)
        patch.setattr(
            archival_release, "preflight_historical_archival_revision", lambda *_args, **_kwargs: wrong_preflight
        )
        patch.setattr(
            archival_release,
            "load_historical_archival_revision_package",
            lambda *_args, **_kwargs: SimpleNamespace(publication_id=package_bindings[0]["publication_id"]),
        )
        with pytest.raises(ValueError, match="failed exact preflight binding"):
            archival_release.load_archival_release(_write_json(tmp_path / "preflight-fail.json", payload), ROOT)

    first_package = registry.packages[archival_release.EXPECTED_PUBLICATION_IDS[0]]
    missing_media_package = first_package.model_copy(update={"archival_media": (first_package.archival_media[0],)})
    good_preflight = SimpleNamespace(status="PASS", publication_id=package_bindings[0]["publication_id"])
    with monkeypatch.context() as patch:
        patch.setattr(archival_release, "_bound_path", lambda *_args, **_kwargs: package_path)
        patch.setattr(
            archival_release, "preflight_historical_archival_revision", lambda *_args, **_kwargs: good_preflight
        )
        patch.setattr(
            archival_release,
            "load_historical_archival_revision_package",
            lambda *_args, **_kwargs: missing_media_package,
        )
        with pytest.raises(ValueError, match="exactly two accepted exhibits"):
            archival_release.load_archival_release(_write_json(tmp_path / "one-media.json", payload), ROOT)

    wrong_post = first_package.post.model_copy(update={"git_blob_sha": "0" * 40})
    wrong_post_package = first_package.model_copy(update={"post": wrong_post})
    with monkeypatch.context() as patch:
        patch.setattr(archival_release, "_bound_path", lambda *_args, **_kwargs: package_path)
        patch.setattr(
            archival_release, "preflight_historical_archival_revision", lambda *_args, **_kwargs: good_preflight
        )
        patch.setattr(
            archival_release,
            "load_historical_archival_revision_package",
            lambda *_args, **_kwargs: wrong_post_package,
        )
        with pytest.raises(ValueError, match="post Git blob differs"):
            archival_release.load_archival_release(_write_json(tmp_path / "wrong-post-blob.json", payload), ROOT)

    with pytest.raises(ValueError, match="outside the exact recurring release"):
        archival_release.build_archival_document(
            ROOT,
            release,
            queue,
            registry,
            profile_path,
            aux["target_binding_path"],
            "not-a-recurring-publication",
        )
    queue_without_first = archival_release.HistoricalArchivalQueue(
        posts=queue.posts[1:],
        digest=queue.digest,
        checked_on=queue.checked_on,
    )
    with pytest.raises(ValueError, match="does not contain requested publication"):
        archival_release.build_archival_document(
            ROOT,
            release,
            queue_without_first,
            registry,
            profile_path,
            aux["target_binding_path"],
            archival_release.EXPECTED_PUBLICATION_IDS[0],
        )

    publication_id = archival_release.EXPECTED_PUBLICATION_IDS[0]
    missing_source_map = dict(registry.sources)
    missing_source_map[publication_id] = ()
    no_sources = archival_release.HistoricalArchivalRegistry(
        packages=registry.packages,
        sources=missing_source_map,
        media=registry.media,
    )
    with pytest.raises(ValueError, match="references missing sources"):
        archival_release.build_archival_document(
            ROOT,
            release,
            queue,
            no_sources,
            profile_path,
            aux["target_binding_path"],
            publication_id,
        )

    wrong_placements = dict(registry.media)
    wrong_placements[publication_id] = tuple(
        {**record, "placement_after": "nonexistent-section"} for record in registry.media[publication_id]
    )
    misplaced_registry = archival_release.HistoricalArchivalRegistry(
        packages=registry.packages,
        sources=registry.sources,
        media=wrong_placements,
    )
    with pytest.raises(ValueError, match="placement did not consume"):
        archival_release.build_archival_document(
            ROOT,
            release,
            queue,
            misplaced_registry,
            profile_path,
            aux["target_binding_path"],
            publication_id,
        )

    with monkeypatch.context() as patch:
        patch.setattr(archival_release, "_target", lambda *_args: object())
        patch.setattr(
            archival_release,
            "render_rich_document",
            lambda *_args, **_kwargs: (
                SimpleNamespace(expected_media_sha256=None, provider_assigned_media_paths=()),
                SimpleNamespace(media_placeholders=(), provider_assigned_media=()),
            ),
        )
        with pytest.raises(ValueError, match="did not bind provider-assigned media evidence"):
            archival_release.build_archival_document(
                ROOT,
                release,
                queue,
                registry,
                profile_path,
                aux["target_binding_path"],
                publication_id,
            )

    expected_ids = tuple(str(record["asset_id"]) for record in registry.media[publication_id])
    with monkeypatch.context() as patch:
        patch.setattr(archival_release, "_target", lambda *_args: object())
        patch.setattr(
            archival_release,
            "render_rich_document",
            lambda *_args, **_kwargs: (
                SimpleNamespace(expected_media_sha256="sha256:" + "a" * 64, provider_assigned_media_paths=("a",)),
                SimpleNamespace(media_placeholders=(), provider_assigned_media=expected_ids[:-1]),
            ),
        )
        with pytest.raises(ValueError, match="render lost exact media identities"):
            archival_release.build_archival_document(
                ROOT,
                release,
                queue,
                registry,
                profile_path,
                aux["target_binding_path"],
                publication_id,
            )


def test_archival_revision_v2_duplicate_media_and_image_probe_guards(tmp_path: Path) -> None:
    package_payload = archival_revision_ref._package()
    first = archival_revision_ref._media(slot="hero", asset_id="img-example-archival-one")
    duplicate_id = archival_revision_ref._media(slot="document", asset_id="img-example-archival-two")
    duplicate_id["asset_id"] = first["asset_id"]
    package_payload["archival_media"] = [first, duplicate_id]
    with pytest.raises(ValueError, match="asset ids must be unique"):
        archival_revision.HistoricalRevisionPackageV2.model_validate(package_payload)

    duplicate_file_package = archival_revision_ref._package()
    first = archival_revision_ref._media(slot="hero", asset_id="img-example-archival-one")
    duplicate_file = archival_revision_ref._media(slot="document", asset_id="img-example-archival-two")
    duplicate_file["accepted_file"] = copy.deepcopy(first["accepted_file"])
    duplicate_file_package["archival_media"] = [first, duplicate_file]
    with pytest.raises(ValueError, match="media paths must be unique"):
        archival_revision.HistoricalRevisionPackageV2.model_validate(duplicate_file_package)

    for image in (
        b"\xff\xd8\x00\x00\x00\x00",
        b"\xff\xd8" + b"\xff" * 5,
        b"\xff\xd8\xff\xda\x00\x00\x00\x00",
        b"\xff\xd8\xff\xff\xff\xc0",
        b"\xff\xd8\xff\xc0\x00\x07\x08\x00\x00\x00\x01",
    ):
        with pytest.raises(ValueError, match=r"JPEG dimensions not found|JPEG dimensions"):
            archival_revision._probe_image(image)

    png = archival_revision_ref._png(20, 10)
    path = tmp_path / "accepted.png"
    path.write_bytes(png)
    ref = HistoricalRevisionGitBlobRef(path="accepted.png", git_blob_sha=archival_revision_ref._git_blob(png))
    identity = {
        "repo_root": tmp_path,
        "sha256": "sha256:" + hashlib.sha256(png).hexdigest(),
        "byte_length": len(png),
        "mime": "image/png",
        "width": 20,
        "height": 10,
    }
    archival_revision._verify_binary_identity(ref, **identity)
    with pytest.raises(ValueError, match="missing archival revision media"):
        archival_revision._verify_binary_identity(
            HistoricalRevisionGitBlobRef(path="absent.png", git_blob_sha="0" * 40),
            **identity,
        )
    with pytest.raises(ValueError, match="Git blob differs"):
        archival_revision._verify_binary_identity(
            ref.model_copy(update={"git_blob_sha": "0" * 40}),
            **identity,
        )
    with pytest.raises(ValueError, match="byte length differs"):
        archival_revision._verify_binary_identity(ref, **{**identity, "byte_length": len(png) + 1})
    with pytest.raises(ValueError, match="probe differs"):
        archival_revision._verify_binary_identity(ref, **{**identity, "width": 21})


def test_archival_remote_canary_and_httpx_default_transport_guards(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    release, queue, registry, _profile_path, aux = _release_fixture()
    publication_id = archival_release.EXPECTED_PUBLICATION_IDS[0]
    records = registry.media[publication_id]

    def matching_get(url: str, *, headers: dict[str, str], timeout: float, follow_redirects: bool) -> httpx.Response:
        assert timeout == 20.0
        assert follow_redirects is False
        record = next(item for item in records if item["raw_url"] == url)
        body = (ROOT / str(record["path"])).read_bytes()
        return httpx.Response(
            200,
            headers={"content-type": str(record["mime"]), "content-length": str(len(body))},
            content=body,
        )

    monkeypatch.setattr(archival_release.httpx, "get", matching_get)
    proofs = archival_release.verify_transport_media_bytes(ROOT, release, registry, publication_id)
    assert len(proofs) == 2

    record = dict(records[0])
    local = (ROOT / str(record["path"])).read_bytes()
    remote = bytes([local[0] ^ 1]) + local[1:]
    with monkeypatch.context() as patch:
        patch.setattr(archival_release, "_sha256", lambda _data: str(record["sha256"]))
        response = httpx.Response(
            200,
            headers={"content-type": str(record["mime"]), "content-length": str(len(remote))},
            content=remote,
        )
        with pytest.raises(ValueError, match="differs from exact committed bytes"):
            archival_release._verify_remote_record(record, response, local)

    wrong_profile = SimpleNamespace(
        project_key="wrong-project",
        channel_username="@wrong",
        provider_writes_authorized=True,
        digest="profile-digest",
    )
    correct_transport = SimpleNamespace(
        chat_id=archival_release.CHAT_ID,
        chat_username=archival_release.CHAT_USERNAME,
        bot_id=archival_release.BOT_ID,
        bot_username=archival_release.BOT_USERNAME,
        can_post_messages=True,
        digest="target-digest",
    )
    with monkeypatch.context() as patch:
        patch.setattr(archival_release, "load_channel_profile", lambda _path: wrong_profile)
        patch.setattr(archival_release, "load_target_binding", lambda _path, _profile: correct_transport)
        with pytest.raises(ValueError, match="profile/target differs"):
            archival_release._target(Path("profile.json"), Path("binding.json"))

    ledger = release_ref.new_ledger(release, queue, tuple(aux["planned_dates"]))
    witness = release_ref._canary_witness(approved=True)
    with pytest.raises(ValueError, match="external canary sync requires an archival historical release"):
        archival_release.sync_external_canary(ledger, {**release, "schema_name": "other"}, witness)

    missing_transport = dict(witness)
    missing_transport.pop("canary_transport_verified_at_utc")
    with pytest.raises(ValueError, match="lacks transport verification"):
        archival_release.sync_external_canary(dict(ledger), release, missing_transport)

    naive_transport = dict(witness)
    naive_transport["canary_transport_verified_at_utc"] = "2026-09-08T18:20:49"
    with pytest.raises(ValueError, match="must be timezone-aware"):
        archival_release.sync_external_canary(dict(ledger), release, naive_transport)

    unapproved_but_claiming_activation = release_ref._canary_witness(approved=False)
    unapproved_but_claiming_activation["canary_editorial_approved_by"] = "reviewer"
    with pytest.raises(ValueError, match="cannot be armed before external editorial approval"):
        archival_release.sync_external_canary(dict(ledger), release, unapproved_but_claiming_activation)

    unbound_approval = release_ref._canary_witness(approved=True)
    unbound_approval["canary_verified_at_utc"] = "2026-09-11T09:00:00+00:00"
    with pytest.raises(ValueError, match="not durably activation-bound"):
        archival_release.sync_external_canary(dict(ledger), release, unbound_approval)

    conflicting_local_activation = dict(ledger)
    conflicting_local_activation["canary_verified_at_utc"] = "2026-09-11T09:00:00+00:00"
    with pytest.raises(ValueError, match="different canary approval"):
        archival_release.sync_external_canary(
            conflicting_local_activation,
            release,
            release_ref._canary_witness(approved=True),
        )


def test_archival_release_requires_a_checked_on_date_across_bound_packages(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original_loader = archival_release.load_historical_archival_revision_package

    def package_without_checked_on(path: Path, *, repo_root: Path) -> Any:
        package = original_loader(path, repo_root=repo_root)
        return package.model_copy(update={"checked_on": None})

    monkeypatch.setattr(archival_release, "load_historical_archival_revision_package", package_without_checked_on)
    with pytest.raises(ValueError, match="has no checked_on evidence"):
        archival_release.load_archival_release(release_ref.RELEASE_PATH, ROOT)
