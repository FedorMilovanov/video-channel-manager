from __future__ import annotations

import copy
import importlib.util
import json
from pathlib import Path

import httpx
import pytest


SRC = Path(__file__).parents[1] / "scripts" / "youtube_exact_video_metadata_repair.py"
SPEC = importlib.util.spec_from_file_location("youtube_exact_metadata", SRC)
assert SPEC and SPEC.loader
module = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(module)


def raw():
    return {
        "id": "Ba-1IHVz3H8",
        "snippet": {
            "channelId": "UCeSJsC6go2c9pdJCuUI1BYA",
            "title": "Действительно ли Вы Знаете Господа? - Пол Вошер",
            "description": "Full verified description\n00:00 First chapter",
            "tags": ["John MacArthur", "Shepherds Conference"],
            "categoryId": "27",
            "defaultLanguage": "ru",
            "defaultAudioLanguage": "ru",
        },
        "status": {
            "uploadStatus": "processed",
            "privacyStatus": "public",
            "license": "creativeCommon",
            "embeddable": True,
            "publicStatsViewable": True,
            "selfDeclaredMadeForKids": False,
            "madeForKids": False,
        },
        "contentDetails": {"duration": "PT51M28S", "hasCustomThumbnail": True},
        "localizations": {"ru": {"title": "Русский заголовок"}, "en-US": {"title": "English title"}},
    }


def plan_from(raw_video):
    before = module.observed(raw_video)
    after = {
        "tags": [
            "Пол Вошер",
            "Paul Washer",
            "Проповедь",
            "Христианство",
            "Покаяние",
            "Евангелие",
            "Обращение",
            "Библия",
            "Бог",
            "Иисус Христос",
        ],
        "license": "youtube",
    }
    return {
        "schema": "youtube-exact-metadata-repair-v1",
        "account": "fedor-milovanov",
        "channel_id": before["channel_id"],
        "video_id": before["video_id"],
        "before": before,
        "after": after,
        "before_sha256": module.digest(before),
        "after_sha256": module.digest(after),
    }


class FakeWriter:
    def __init__(self, video):
        self.video = video
        self.requests = []

    def _request(self, method, resource, *, params, json_body=None, require_write=False):
        self.requests.append((method, resource, copy.deepcopy(json_body), require_write))
        if method == "GET":
            return {"items": [copy.deepcopy(self.video)]}
        assert require_write and method == "PUT" and resource == "videos"
        assert params["part"] == "snippet,status"
        assert json_body["id"] == self.video["id"]
        self.video["snippet"].update(json_body["snippet"])
        self.video["status"].update(json_body["status"])
        return copy.deepcopy(self.video)


class HttpMockWriter:
    """Serialize the real request through HTTPX while keeping all I/O in MockTransport."""

    def __init__(self, video, data_dir):
        self.video = copy.deepcopy(video)
        self.token_store = type("Store", (), {"data_dir": data_dir})()
        self.requests: list[httpx.Request] = []
        self.client = httpx.Client(transport=httpx.MockTransport(self._handle))

    def _handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.method == "GET":
            return httpx.Response(200, json={"items": [copy.deepcopy(self.video)]})
        assert request.method == "PUT"
        payload = json.loads(request.content)
        assert request.url.params["part"] == "snippet,status"
        self.video["snippet"].update(payload["snippet"])
        self.video["status"].update(payload["status"])
        return httpx.Response(200, json=copy.deepcopy(self.video))

    def _request(self, method, resource, *, params, json_body=None, require_write=False):
        response = self.client.request(
            method,
            f"https://youtube.mock.invalid/v3/{resource}",
            params=params,
            json=json_body,
        )
        response.raise_for_status()
        return response.json()


@pytest.fixture
def isolated_lifecycle_state(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    state_path = tmp_path / "lifecycle-state" / f"{module.TARGET_VIDEO_ID}.json"
    monkeypatch.setattr(module, "single_use_state_path", lambda: state_path)
    return state_path


def test_independently_confirmed_plan_pins_target_and_tag_content(tmp_path: Path, isolated_lifecycle_state: Path):
    source = raw()
    plan = plan_from(source)
    approved_digest = module.digest(plan)
    writer = HttpMockWriter(source, tmp_path / "positive-data")
    result = module.execute(
        plan,
        writer,
        account="fedor-milovanov",
        channel="UCeSJsC6go2c9pdJCuUI1BYA",
        execute_write=True,
        confirmed_plan_sha256=approved_digest,
        backup_path=tmp_path / "positive-backup.json",
        receipt_path=tmp_path / "positive-receipt.json",
    )
    puts = [request for request in writer.requests if request.method == "PUT"]
    assert result["status"] == "completed_live_verified"
    assert [request.method for request in writer.requests] == ["GET", "PUT", "GET"]
    assert len(puts) == 1
    expected_body = {
        "id": source["id"],
        "snippet": {
            "title": source["snippet"]["title"],
            "categoryId": source["snippet"]["categoryId"],
            "description": source["snippet"]["description"],
            "tags": plan["after"]["tags"],
            "defaultLanguage": source["snippet"]["defaultLanguage"],
            "defaultAudioLanguage": source["snippet"]["defaultAudioLanguage"],
        },
        "status": {
            "privacyStatus": source["status"]["privacyStatus"],
            "license": plan["after"]["license"],
            "embeddable": source["status"]["embeddable"],
            "publicStatsViewable": source["status"]["publicStatsViewable"],
            "selfDeclaredMadeForKids": source["status"]["selfDeclaredMadeForKids"],
        },
    }
    assert puts[0].content == json.dumps(expected_body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    writer.client.close()

    retry_writer = HttpMockWriter(source, tmp_path / "different-token-store")
    with pytest.raises(ValueError, match="Single-use repair already consumed or pending"):
        module.execute(
            plan,
            retry_writer,
            account="fedor-milovanov",
            channel="UCeSJsC6go2c9pdJCuUI1BYA",
            execute_write=True,
            confirmed_plan_sha256=approved_digest,
            backup_path=tmp_path / "positive-retry-backup.json",
            receipt_path=tmp_path / "positive-retry-receipt.json",
        )
    assert retry_writer.requests == []
    lifecycle = json.loads(isolated_lifecycle_state.read_text(encoding="utf-8"))
    assert lifecycle["status"] == "completed_live_verified"
    assert lifecycle["provider_writes_attempted"] == 1
    retry_writer.client.close()

    unconfirmed_writer = HttpMockWriter(source, tmp_path / "unconfirmed-data")
    with pytest.raises(ValueError, match="independent --confirm-plan-sha256"):
        module.execute(
            plan,
            unconfirmed_writer,
            account="fedor-milovanov",
            channel="UCeSJsC6go2c9pdJCuUI1BYA",
            execute_write=True,
            backup_path=tmp_path / "unconfirmed-backup.json",
            receipt_path=tmp_path / "unconfirmed-receipt.json",
        )
    assert unconfirmed_writer.requests == []
    unconfirmed_writer.client.close()

    other_target = copy.deepcopy(source)
    other_target["id"] = "SYNTHETIC01"
    other_plan = plan_from(other_target)
    other_writer = HttpMockWriter(other_target, tmp_path / "other-data")
    with pytest.raises(ValueError, match="Wrong target video"):
        module.execute(
            other_plan,
            other_writer,
            account="fedor-milovanov",
            channel="UCeSJsC6go2c9pdJCuUI1BYA",
            execute_write=True,
            confirmed_plan_sha256=module.digest(other_plan),
            backup_path=tmp_path / "other-backup.json",
            receipt_path=tmp_path / "other-receipt.json",
        )
    assert other_writer.requests == []
    other_writer.client.close()

    changed_tags = copy.deepcopy(plan)
    changed_tags["after"]["tags"][0] = "independently-changed-tag"
    changed_tags["after_sha256"] = module.digest(changed_tags["after"])
    changed_writer = HttpMockWriter(source, tmp_path / "changed-data")
    with pytest.raises(ValueError, match="independent --confirm-plan-sha256"):
        module.execute(
            changed_tags,
            changed_writer,
            account="fedor-milovanov",
            channel="UCeSJsC6go2c9pdJCuUI1BYA",
            execute_write=True,
            confirmed_plan_sha256=approved_digest,
            backup_path=tmp_path / "changed-backup.json",
            receipt_path=tmp_path / "changed-receipt.json",
        )
    assert changed_writer.requests == []
    changed_writer.client.close()


def test_plan_rejects_cross_channel_and_cross_speaker_tags():
    p = plan_from(raw())
    module.validate_plan(p)
    p["channel_id"] = "wrong"
    with pytest.raises(ValueError, match="Wrong owner"):
        module.validate_plan(p)
    p = plan_from(raw())
    p["after"]["tags"].append("John MacArthur")
    p["after_sha256"] = module.digest(p["after"])
    with pytest.raises(ValueError, match="Cross-speaker"):
        module.validate_plan(p)


def test_mismatch_in_description_privacy_or_localization_refuses_get_only():
    for field in ("description", "privacyStatus", "localizations"):
        source = raw()
        plan = plan_from(source)
        live = copy.deepcopy(source)
        if field == "description":
            live["snippet"]["description"] += " manual edit"
        elif field == "privacyStatus":
            live["status"]["privacyStatus"] = "private"
        else:
            live["localizations"]["en-US"]["title"] += " changed"
        writer = FakeWriter(live)
        with pytest.raises(ValueError, match="Owner state mismatch"):
            module.execute(
                plan, writer, account="fedor-milovanov", channel="UCeSJsC6go2c9pdJCuUI1BYA", execute_write=False
            )
        assert all(m[0] == "GET" for m in writer.requests)


def test_dry_run_only_reads():
    v = raw()
    writer = FakeWriter(v)
    p = plan_from(v)
    result = module.execute(
        p, writer, account="fedor-milovanov", channel="UCeSJsC6go2c9pdJCuUI1BYA", execute_write=False
    )
    assert result["status"] == "dry_run_verified"
    assert result["plan_sha256"] == module.digest(p)
    assert len(writer.requests) == 1 and writer.requests[0][0] == "GET"


def test_update_body_leaves_description_and_status_identity_untouched():
    video = raw()
    tags = plan_from(video)["after"]["tags"]
    body = module.update_body(video, tags=tags, license="youtube")
    assert body["snippet"]["title"] == video["snippet"]["title"]
    assert body["snippet"]["description"] == video["snippet"]["description"]
    assert body["snippet"]["defaultAudioLanguage"] == "ru"
    assert body["status"]["privacyStatus"] == "public"
    assert body["status"]["selfDeclaredMadeForKids"] is False
    assert "uploadStatus" not in body["status"] and "madeForKids" not in body["status"]
    assert body["status"]["license"] == "youtube"


def test_after_readback_guards_every_unchanged_field():
    v = raw()
    plan = plan_from(v)
    v2 = copy.deepcopy(v)
    v2["snippet"]["tags"] = plan["after"]["tags"]
    v2["status"]["license"] = "youtube"
    module.validate_live(plan, v2, after=True)
    v2["contentDetails"]["hasCustomThumbnail"] = False
    with pytest.raises(ValueError, match="has_custom_thumbnail"):
        module.validate_live(plan, v2, after=True)


class LiveFakeWriter(FakeWriter):
    def __init__(self, video, data_dir, *, fail_put=False):
        super().__init__(video)
        self.token_store = type("Store", (), {"data_dir": data_dir})()
        self.fail_put = fail_put

    def _request(self, method, resource, *, params, json_body=None, require_write=False):
        if method == "PUT" and self.fail_put:
            self.requests.append((method, resource, None, require_write))
            raise RuntimeError("Simulated ambiguous HTTP response")
        return super()._request(method, resource, params=params, json_body=json_body, require_write=require_write)


def test_guarded_execution_preserves_contents_and_writes_exactly_once(tmp_path: Path, isolated_lifecycle_state: Path):
    v = raw()
    p = plan_from(v)
    approved_digest = module.digest(p)
    writer = LiveFakeWriter(v, tmp_path)
    backup = tmp_path / "metadata-original.json"
    receipt = tmp_path / "metadata-result.json"
    result = module.execute(
        p,
        writer,
        account="fedor-milovanov",
        channel="UCeSJsC6go2c9pdJCuUI1BYA",
        execute_write=True,
        confirmed_plan_sha256=approved_digest,
        backup_path=backup,
        receipt_path=receipt,
    )
    assert result["status"] == "completed_live_verified"
    assert [x[0] for x in writer.requests] == ["GET", "PUT", "GET"]
    assert backup.is_file() and receipt.is_file()
    assert writer.video["snippet"]["description"] == v["snippet"]["description"]
    assert writer.video["status"]["privacyStatus"] == "public"
    assert writer.video["status"]["license"] == "youtube"
    assert writer.video["localizations"] == v["localizations"]
    with pytest.raises(ValueError, match="journals"):
        module.execute(
            p,
            writer,
            account="fedor-milovanov",
            channel="UCeSJsC6go2c9pdJCuUI1BYA",
            execute_write=True,
            confirmed_plan_sha256=approved_digest,
            backup_path=backup,
            receipt_path=receipt,
        )


def test_ambiguous_mutation_not_retried_and_journal_kept(tmp_path: Path, isolated_lifecycle_state: Path):
    v = raw()
    p = plan_from(v)
    approved_digest = module.digest(p)
    writer = LiveFakeWriter(v, tmp_path, fail_put=True)
    backup = tmp_path / "backup.json"
    receipt = tmp_path / "receipt.json"
    with pytest.raises(RuntimeError, match="ambiguous"):
        module.execute(
            p,
            writer,
            account="fedor-milovanov",
            channel="UCeSJsC6go2c9pdJCuUI1BYA",
            execute_write=True,
            confirmed_plan_sha256=approved_digest,
            backup_path=backup,
            receipt_path=receipt,
        )
    assert [x[0] for x in writer.requests] == ["GET", "PUT"]
    assert backup.is_file()
    state = json.loads(receipt.read_text(encoding="utf-8"))
    assert state["status"] == "pending_reconciliation"
    assert state["provider_writes_attempted"] == 1

    retry_writer = LiveFakeWriter(v, tmp_path)
    with pytest.raises(ValueError, match="Single-use repair already consumed or pending"):
        module.execute(
            p,
            retry_writer,
            account="fedor-milovanov",
            channel="UCeSJsC6go2c9pdJCuUI1BYA",
            execute_write=True,
            confirmed_plan_sha256=approved_digest,
            backup_path=tmp_path / "retry-backup.json",
            receipt_path=tmp_path / "retry-receipt.json",
        )
    assert retry_writer.requests == []
    lifecycle = json.loads(isolated_lifecycle_state.read_text(encoding="utf-8"))
    assert lifecycle["status"] == "pending_reconciliation"
    assert lifecycle["provider_writes_attempted"] == 1


def test_youtube_reorders_tags_without_changing_membership() -> None:
    source = raw()
    plan = plan_from(source)
    live = copy.deepcopy(source)
    live["snippet"]["tags"] = sorted(plan["after"]["tags"], key=str.casefold)
    live["status"]["license"] = "youtube"
    assert live["snippet"]["tags"] != plan["after"]["tags"]
    module.validate_live(plan, live, after=True)
    # Real metadata drift must still fail: no extra, dropped or duplicated tags.
    live["snippet"]["tags"] = live["snippet"]["tags"][:-1]
    with pytest.raises(ValueError, match="tags"):
        module.validate_live(plan, live, after=True)
    live["snippet"]["tags"] = list(plan["after"]["tags"])
    live["snippet"]["tags"][-1] = live["snippet"]["tags"][0]
    with pytest.raises(ValueError, match="tags"):
        module.validate_live(plan, live, after=True)
