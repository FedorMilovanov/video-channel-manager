"""Regression checks for the owner-accepted Charnock credit/quote patch."""

from __future__ import annotations

import copy
import json

import pytest

from scripts import charnock_telegraph_credit_revision as revision

from scripts.charnock_telegraph_credit_revision import load_pair, prepare_nodes, same_tree
from scripts.charnock_telegraph_surgical_revision import UnsafeRevision


@pytest.mark.parametrize("key,expected_count", [("11", 2), ("12", 1), ("13", 1)])
def test_exact_patch_preserves_all_unrelated_live_nodes(key: str, expected_count: int) -> None:
    _, old, new = load_pair(key)
    live = copy.deepcopy(old.nodes)
    # Telegraph may supply heading IDs. Preserve these existing anchors.
    heading = next(node for node in live if isinstance(node, dict) and node.get("tag") == "h3")
    heading["attrs"] = {"id": "existing-live-heading"}
    before = copy.deepcopy(live)
    effect, after, indices = prepare_nodes(key, live, old.nodes, new.nodes)
    assert effect == "READY_FOR_REVIEW_NO_POST"
    assert len(indices) == expected_count
    assert indices[-1] == len(live)
    assert len(after) == len(live) + 1
    assert live == before
    assert after[0] == before[0]  # exact cover node
    assert all(after[i] == node for i, node in enumerate(before) if i not in indices)
    assert same_tree(after, new.nodes)
    effect, unchanged, indices = prepare_nodes(key, after, old.nodes, new.nodes)
    assert effect == "ALREADY_CORRECT_NO_POST"
    assert unchanged == after
    assert indices == []


@pytest.mark.parametrize("key", ["11", "12", "13"])
def test_drift_in_existing_cover_fails_closed(key: str) -> None:
    _, old, new = load_pair(key)
    live = copy.deepcopy(old.nodes)
    live[0]["children"][0]["attrs"]["src"] = "https://example.invalid/other.jpg"
    with pytest.raises(UnsafeRevision, match="Live page differs"):
        prepare_nodes(key, live, old.nodes, new.nodes)


def test_unrelated_candidate_mutation_rejected() -> None:
    _, old, new = load_pair("12")
    changed = copy.deepcopy(new.nodes)
    changed[0]["children"][0]["attrs"]["src"] = "https://example.invalid/other.jpg"
    with pytest.raises(UnsafeRevision, match="only append"):
        prepare_nodes("12", old.nodes, old.nodes, changed)


def test_apply_requires_durable_claim_before_single_provider_call(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []
    live = {
        "path": "existing",
        "url": "https://telegra.ph/existing",
        "title": "Original",
        "author_name": "Господь Бог",
        "author_url": "https://t.me/lordchrist",
        "image_url": "https://example.invalid/cover.jpg",
        "content": [{"tag": "figure"}, {"tag": "p", "children": ["original"]}],
    }
    proposed = [*live["content"], {"tag": "p", "children": ["credit"]}]
    before = revision.sha_content(live["content"])
    after = revision.sha_content(proposed)
    result = {
        "path": "existing",
        "effect": "READY_FOR_REVIEW_NO_POST",
        "before_sha256": before,
        "after_sha256": after,
    }
    monkeypatch.setattr(revision, "require_owner_dispatch", lambda key: ("a" * 40, before, after))
    monkeypatch.setattr(revision, "build_plan", lambda key: (result, live, proposed))
    monkeypatch.setattr(revision, "require_current_main", lambda: "a" * 40)
    monkeypatch.setattr(revision, "verify_ownership", lambda token, path: calls.append("ownership"))
    monkeypatch.setenv("LORDCHRIST_TELEGRAPH_ACCESS_TOKEN", "test-token")

    def persist(key: str, data: dict, *, previous_blob: str | None = None) -> str:
        if data["state"] == "claimed_may_exist":
            assert previous_blob is None
            calls.append("claim")
        else:
            assert previous_blob == "b" * 40
            calls.append("verified")
        return "b" * 40

    def fetch(path: str) -> dict:
        return {**live, "content": proposed} if "post" in calls else live

    def post(path: str, fields: dict) -> dict:
        assert calls == ["ownership", "claim"]
        calls.append("post")
        return {"path": "existing"}

    monkeypatch.setattr(revision, "persist_receipt", persist)
    monkeypatch.setattr(revision, "get_public_page", fetch)
    monkeypatch.setattr(revision, "post_form", post)
    assert revision.apply("11")["state"] == "verified"
    assert calls == ["ownership", "claim", "post", "verified"]

    calls.clear()

    def existing_claim(*args: object, **kwargs: object) -> str:
        raise UnsafeRevision("Existing claim")

    monkeypatch.setattr(revision, "persist_receipt", existing_claim)
    with pytest.raises(UnsafeRevision, match="Existing claim"):
        revision.apply("11")
    assert calls == ["ownership"]


@pytest.mark.parametrize(
    "key,expected_indices,expected_count",
    [
        (revision.EDITORIAL_V2, [15, 18, 25, 32, 35, 38, 39], 57),
        (
            revision.EDITORIAL_06,
            [
                10,
                14,
                21,
                30,
                31,
                35,
                37,
                42,
                45,
                48,
                49,
                51,
                54,
                58,
                61,
                62,
                65,
                71,
                72,
                75,
                78,
                81,
                84,
                87,
                94,
                95,
                97,
                111,
                113,
                133,
                134,
            ],
            137,
        ),
    ],
)
def test_editorial_revision_preserves_existing_page_and_footer(
    key: str, expected_indices: list[int], expected_count: int
) -> None:
    _, old, new = load_pair(key)
    if key == revision.EDITORIAL_06:
        assert new.article_sha256 == "sha256:641a1e307d3c254a31010971f10c443cebaeba2bd968880b2b86ae901ee39da2"
    live = copy.deepcopy(old.nodes)
    heading = next(node for node in live if isinstance(node, dict) and node.get("tag") == "h3")
    heading["attrs"] = {"id": "existing-live-heading"}
    before = copy.deepcopy(live)
    effect, proposed, indices = prepare_nodes(key, live, old.nodes, new.nodes)
    assert effect == "READY_FOR_REVIEW_NO_POST"
    assert indices == expected_indices
    assert len(proposed) == len(before) == expected_count
    assert live == before
    assert all(proposed[i] == node for i, node in enumerate(before) if i not in indices)
    assert proposed[0] == before[0] and proposed[-1] == before[-1]
    assert same_tree(proposed, new.nodes)
    assert prepare_nodes(key, proposed, old.nodes, new.nodes) == ("ALREADY_CORRECT_NO_POST", proposed, [])
    drift = copy.deepcopy(before)
    drift[0]["children"][0]["attrs"]["src"] = "https://example.invalid/other.jpg"
    with pytest.raises(UnsafeRevision, match="Live page differs"):
        prepare_nodes(key, drift, old.nodes, new.nodes)


def test_article_06_candidate_resolves_source_audit_findings() -> None:
    candidate_path = revision.ROOT / revision.CANDIDATES[revision.EDITORIAL_06][0]
    document = json.loads(candidate_path.read_text(encoding="utf-8"))
    blocks = {block["block_id"]: block for block in document["blocks"]}

    def content(block: dict) -> str:
        parts: list[str] = []
        value = block.get("text")
        if isinstance(value, str):
            parts.append(value)
        elif isinstance(value, list):
            for item in value:
                if isinstance(item, str):
                    parts.append(item)
                elif isinstance(item, dict):
                    parts.append(str(item.get("text", "")))
        for child in block.get("blocks", []):
            parts.append(content(child))
        return "".join(parts)

    p3_text = content(blocks["p-3"])
    assert "Филона Иудея" in p3_text and "«Догматическое богословие» Петавия" in p3_text
    assert "Примечание 67, стоящее после этого тезиса" in p3_text
    assert "Затем Чарнок переходит к аналогии с лютней" in p3_text
    assert "кленовую деку" not in content(blocks["p-3"])
    assert "противоположные качества" in content(blocks["p-6"])
    assert "честный торг" not in content(blocks["p-9"])
    assert "не вторгаясь в чужие пределы" in content(blocks["q-10"])
    assert "грабя соседей" not in content(blocks["q-10"])
    assert "глаз приспособлен к солнцу" in content(blocks["p-11"])
    assert "более удивительно, чем" in content(blocks["q-11"])
    assert "Лессий" in content(blocks["p-12"]) and "Гассенди" in content(blocks["p-12"])
    assert "раннемодерной космологической картины" in content(blocks["p-14"])
    p15_text = content(blocks["p-15"])
    assert "мореходной навигации" not in p15_text
    assert "а не о морской навигации или календарном счёте" in p15_text
    assert "в следующем подразделе" in content(blocks["p-16"])
    assert "водный путь" in content(blocks["p-17"])
    assert "нашими иллюстрациями" in content(blocks["p-18"])
    assert "диких ослов" in content(blocks["p-19"]) and "куланов" not in content(blocks["p-19"])
    assert "пять благ моря" in content(blocks["p-22"])
    assert "здесь нет рассуждения" in content(blocks["p-23"]).casefold()
    assert "перекрёстная ссылка автора статьи" in content(blocks["p-24"])
    assert "современная метафора" in content(blocks["p-25"])
    p26_text = content(blocks["p-26"])
    assert "Сноска 77 на Моиза Амиро стоит после следующего тезиса" in p26_text
    assert "не подтверждает сравнение с кровообращением" in p26_text
    assert "священник" not in content(blocks["p-28"])
    assert "наши иллюстрации" in content(blocks["p-29"])
    assert "только Морне" in content(blocks["p-34"])
    assert "Тепло крови" not in content(blocks["p-41"])
    assert "священническое служение" not in content(blocks["p-42"])
    p45_text = content(blocks["p-45"])
    assert "§38" in p45_text and "самостоятельная патристическая параллель" in p45_text
    assert "примечание 66 (Петавий, т. I, кн. I, гл. 2, с. 10–11)" in p45_text
    assert "к предыдущему рассуждению о необходимом бытии Бога, а не к образу лютни" in p45_text
    assert "Примечание 67 (Филон и Петавий) сопровождает тезис о произведении искусства" in p45_text
    assert "примечание 68 (Афанасий через Петавия) — аналогию города и правителя" in p45_text
    source_ids = {source["source_id"] for source in document["sources"]}
    assert {"src-36-charnock-1864", "src-37-athanasius-cg38"} <= source_ids


def test_article_06_apply_is_plan_only(monkeypatch: pytest.MonkeyPatch) -> None:
    def unexpected_dispatch(*args: object) -> None:
        pytest.fail("Plan-only correction must stop before owner dispatch")

    monkeypatch.setattr(revision, "require_owner_dispatch", unexpected_dispatch)
    with pytest.raises(UnsafeRevision, match="plan-only"):
        revision.apply(revision.EDITORIAL_06)
    with pytest.raises(UnsafeRevision, match="not enabled"):
        revision.apply("future-editorial-revision")
