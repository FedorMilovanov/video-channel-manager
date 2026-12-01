from __future__ import annotations

import copy
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import video_channel_manager.telegram_quote_depth as depth

ROOT = Path(__file__).resolve().parents[1]
CONTENT = ROOT / "content/telegram/lordchrist"
AUDIT_PATH = CONTENT / "quote-depth-audit-v1.json"
REPLACEMENTS_PATH = CONTENT / "quote-depth-replacements-v1.json"
RELEASE_PATH = CONTENT / "successor-depth-release-v1.json"
ACTIVATION_PATH = CONTENT / "successor-depth-activation-v1.json"
RESTORE_PATH = CONTENT / "successor-depth-restore-v1.json"
CANDIDATE_PATH = CONTENT / "successor-quotes-v1.json"


def _json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def test_depth_audit_rejects_bad_replacement_bindings_inventory_and_counts() -> None:
    with pytest.raises(ValueError, match="replacement verdict requires replacement_key"):
        depth.DepthAuditEntry.model_validate(
            {
                "sequence": 11,
                "publication_id": "lordchrist-successor-test-case",
                "verdict": "replace",
                "score_10": 8,
                "rationale_ru": "This rationale has enough detail for a reviewed audit record.",
            }
        )
    with pytest.raises(ValueError, match="only replacement verdicts may carry replacement_key"):
        depth.DepthAuditEntry.model_validate(
            {
                "sequence": 11,
                "publication_id": "lordchrist-successor-test-case",
                "verdict": "keep",
                "score_10": 8,
                "rationale_ru": "This rationale has enough detail for a reviewed audit record.",
                "replacement_key": "valid-replacement-key",
            }
        )

    payload = _json(AUDIT_PATH)
    for mutate, message in (
        (lambda data: data["entries"].pop(), "exactly 60"),
        (lambda data: data["entries"].__setitem__(0, data["entries"][1]), "sequences 1..60 exactly"),
        (lambda data: data["entries"][0].__setitem__("verdict", "keep"), "original 10-card history"),
    ):
        broken = copy.deepcopy(payload)
        mutate(broken)
        with pytest.raises(ValueError, match=message):
            depth.DepthAudit.model_validate(broken)

    audit = depth.load_depth_audit(AUDIT_PATH)
    summary = audit.summary.model_copy(update={"future_keep": 28})
    with pytest.raises(ValueError, match="keep count differs"):
        audit.model_copy(update={"summary": summary}).exact_inventory()
    summary = audit.summary.model_copy(update={"future_replace": 20})
    with pytest.raises(ValueError, match="replacement count differs"):
        audit.model_copy(update={"summary": summary}).exact_inventory()


def test_depth_replacements_reject_duplicate_tags_context_rights_and_inventory() -> None:
    payload = _json(REPLACEMENTS_PATH)
    for mutate, message in (
        (lambda item: item.__setitem__("hashtags", ["#same", "#same"]), "2..6 unique hashtags"),
        (lambda item: item.__setitem__("hashtags", ["#valid", "#bad tag"]), "compact #tokens"),
        (
            lambda item: item.__setitem__("editorial_context_ru", "Пояснение: " + item["editorial_context_ru"]),
            "presentation label",
        ),
        (
            lambda item: item.__setitem__("editorial_context_ru", "© " + item["editorial_context_ru"]),
            "attribution presentation",
        ),
    ):
        broken = copy.deepcopy(payload["entries"][0])
        mutate(broken)
        with pytest.raises(ValueError, match=message):
            depth.DepthReplacementEntry.model_validate(broken)

    modern = copy.deepcopy(payload["entries"][0])
    modern["source"]["source_tier"] = "official_author_or_ministry"
    modern["source"]["rights_class"] = "modern_short_quote_editorial_context"
    modern["source"]["exact_fragment"] = "Reviewed source words establish this short exact fragment for testing."
    modern["quote_ru"] = " ".join(["Слово"] + ["важно"] * 25) + "."
    with pytest.raises(ValueError, match="exceeds 25 words"):
        depth.DepthReplacementEntry.model_validate(modern)

    for mutate, message in (
        (lambda data: data["entries"].pop(), "preserve all 21"),
        (
            lambda data: data["entries"][1].__setitem__("replacement_key", data["entries"][0]["replacement_key"]),
            "keys must be unique",
        ),
        (
            lambda data: data["entries"][1]["source"].__setitem__(
                "exact_fragment", data["entries"][0]["source"]["exact_fragment"]
            ),
            "source fragments must be unique",
        ),
    ):
        broken = copy.deepcopy(payload)
        mutate(broken)
        with pytest.raises(ValueError, match=message):
            depth.DepthReplacementRegistry.model_validate(broken)


def test_depth_release_and_activation_reject_inconsistent_migration_counts() -> None:
    release = depth.load_depth_release(RELEASE_PATH)
    for updates, message in (
        ({"future_post_count": release.future_post_count - 1}, "future count does not match"),
        ({"future_keep_count": release.future_keep_count + 1}, "keep/replace counts do not cover"),
        ({"transition_identity": "after_v1_exactly_14_published_45_pending"}, "transition identity does not match"),
    ):
        with pytest.raises(ValueError, match=message):
            release.model_copy(update=updates).migration_counts()

    activation = depth.load_depth_activation(ACTIVATION_PATH)
    with pytest.raises(ValueError, match="must cover all 60 source slots"):
        activation.model_copy(
            update={"required_pending_suffix": activation.required_pending_suffix - 1}
        ).exact_boundary()

    restore = depth.load_depth_restore(RESTORE_PATH)
    restore_cases = (
        ({"base_release_id": "other-release"}, "exact sealed depth-v2 release"),
        ({"normalized_queue_digest": restore.base_queue_digest}, "change the queue identity digest"),
        ({"restores": tuple(reversed(restore.restores))}, "exactly the reviewed pending anaphora slots"),
        ({"handoff_published_prefix": 32}, "strictly inside the pending suffix"),
    )
    for updates, message in restore_cases:
        with pytest.raises(ValueError, match=message):
            restore.model_copy(update=updates).exact_restore_inventory()


def test_depth_restore_quote_must_be_normalized_and_name_its_own_subject() -> None:
    restore_payload = _json(RESTORE_PATH)
    entry = restore_payload["restores"][0]
    spaced = copy.deepcopy(entry)
    spaced["restored_quote_ru"] = spaced["restored_quote_ru"].replace("Христос стал", "Христос  стал")
    with pytest.raises(ValueError, match="normalized single-line sentence"):
        depth.DepthRestoreEntry.model_validate(spaced)

    anaphoric = copy.deepcopy(entry)
    anaphoric["restored_quote_ru"] = "Они должны быть ясно названы, чтобы читатель мог понять завершённую мысль."
    with pytest.raises(ValueError, match="must name its own subject"):
        depth.DepthRestoreEntry.model_validate(anaphoric)


def test_depth_presentation_text_and_source_helpers_cover_edge_cases(tmp_path: Path) -> None:
    quoted = depth._presentation_identity("Жан Кальвин, «Наставление», книга I")
    assert (quoted.author, quoted.work) == ("Жан Кальвин", "Наставление, книга I")
    fallback = depth._presentation_identity("Автор, книга без кавычек")
    assert (fallback.author, fallback.work) == ("Автор", "книга без кавычек")
    with pytest.raises(ValueError, match="no author/work separator"):
        depth._presentation_identity("неполная атрибуция")

    with pytest.raises(ValueError, match="semantic text cannot contain legacy"):
        depth._render_depth_text(
            quote_ru="Пояснение: подпись", attribution_ru="Автор, книга", context_ru="Контекст", hashtags=("#тег",)
        )
    with pytest.raises(ValueError, match="attribution cannot contain legacy"):
        depth._render_depth_text(
            quote_ru="Полная цитата.",
            attribution_ru="© Автор, книга",
            context_ru="Контекст",
            hashtags=("#тег",),
        )

    quote, fragment = depth._raw_source_first_sentence(CANDIDATE_PATH, 1)
    assert quote.endswith(".") and fragment
    with pytest.raises(ValueError, match="invalid successor source corpus"):
        depth._raw_source_first_sentence(tmp_path / "missing.json", 1)

    for data, message in (
        ({"posts": []}, "no card"),
        ({"posts": [{"sequence": 1, "quote_ru": "", "source": {"exact_fragment": ""}}]}, "lacks the quotation"),
        ({"posts": []}, "no card for sequence 2"),
    ):
        source_path = tmp_path / f"source-{len(list(tmp_path.iterdir()))}.json"
        source_path.write_text(json.dumps(data), encoding="utf-8")
        sequence = 1 if message != "no card for sequence 2" else 2
        with pytest.raises(ValueError, match=message):
            depth._raw_source_first_sentence(source_path, sequence)


def test_sealed_release_identity_guards_reject_drift(tmp_path: Path) -> None:
    release = depth.load_depth_release(RELEASE_PATH)
    activation = depth.load_depth_activation(ACTIVATION_PATH)
    audit_bytes = AUDIT_PATH.read_bytes()
    replacement_bytes = REPLACEMENTS_PATH.read_bytes()

    def verify(*, source_digest: str = release.source_v1_queue_digest, **updates: Any) -> None:
        current_release = updates.get("release", release)
        current_activation = updates.get("activation", activation)
        audit_path = updates.get("audit_path", AUDIT_PATH)
        replacement_path = updates.get("replacements_path", REPLACEMENTS_PATH)
        depth._verify_release_identity(
            source_digest=source_digest,
            audit_path=audit_path,
            replacements_path=replacement_path,
            release=current_release,
            activation=current_activation,
        )

    with pytest.raises(ValueError, match="source successor digest differs"):
        verify(source_digest="sha256:" + "0" * 64)

    audit_copy = tmp_path / "audit.json"
    audit_copy.write_bytes(audit_bytes + b" ")
    with pytest.raises(ValueError, match="audit Git blob differs"):
        verify(audit_path=audit_copy)

    replacements_copy = tmp_path / "replacements.json"
    replacements_copy.write_bytes(replacement_bytes + b" ")
    with pytest.raises(ValueError, match="replacement Git blob differs"):
        verify(replacements_path=replacements_copy)

    with pytest.raises(ValueError, match="release identity digest mismatch"):
        verify(release=release.model_copy(update={"normalized_queue_digest": "sha256:" + "0" * 64}))
    with pytest.raises(ValueError, match="activation differs from the sealed release"):
        verify(activation=activation.model_copy(update={"release_id": "other-release"}))
    with pytest.raises(ValueError, match="published prefix differs"):
        verify(activation=activation.model_copy(update={"required_published_prefix": 15}))
    with pytest.raises(ValueError, match="pending suffix differs"):
        verify(activation=activation.model_copy(update={"required_pending_suffix": 45}))
    with pytest.raises(ValueError, match="policy id differs"):
        verify(activation=activation.model_copy(update={"presentation_policy_id": "other-policy"}))
    with pytest.raises(ValueError, match="policy digest differs"):
        verify(activation=activation.model_copy(update={"presentation_policy_sha256": "sha256:" + "0" * 64}))


def test_reviewed_partition_rejects_audit_registry_and_release_count_drift() -> None:
    audit = depth.load_depth_audit(AUDIT_PATH)
    replacements = depth.load_depth_replacements(REPLACEMENTS_PATH)
    release = depth.load_depth_release(RELEASE_PATH)

    changed_entries = list(audit.entries)
    replaced_index = next(index for index, entry in enumerate(changed_entries) if entry.verdict == "replace")
    changed_entries[replaced_index] = changed_entries[replaced_index].model_copy(
        update={"replacement_key": "unreviewed-replacement-key"}
    )
    with pytest.raises(ValueError, match="replacement keys differ"):
        depth._reviewed_partition(audit.model_copy(update={"entries": tuple(changed_entries)}), replacements, release)

    for updates, message in (
        ({"future_keep_count": release.future_keep_count + 1}, "future keep count differs"),
        ({"future_replace_count": release.future_replace_count + 1}, "future replacement count differs"),
        (
            {"superseded_replacement_count": release.superseded_replacement_count + 1},
            "superseded replacement count differs",
        ),
    ):
        with pytest.raises(ValueError, match=message):
            depth._reviewed_partition(audit, replacements, release.model_copy(update=updates))

    entries = list(audit.entries)
    future_keep_index = next(
        index
        for index, entry in enumerate(
            entries[release.handoff_published_prefix :], start=release.handoff_published_prefix
        )
        if entry.verdict == "keep"
    )
    existing_key = next(entry.replacement_key for entry in entries if entry.verdict == "replace")
    entries[future_keep_index] = entries[future_keep_index].model_copy(
        update={"verdict": "replace", "replacement_key": existing_key}
    )
    moved_replacement = audit.model_copy(update={"entries": tuple(entries)})
    adjusted_release = release.model_copy(
        update={
            "future_keep_count": release.future_keep_count - 1,
            "future_replace_count": release.future_replace_count + 1,
        }
    )
    with pytest.raises(ValueError, match="selected or explicitly superseded"):
        depth._reviewed_partition(moved_replacement, replacements, adjusted_release)


def test_depth_builder_rejects_wrong_sealed_source_digest(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(depth, "load_successor_corpus", lambda *_args, **_kwargs: SimpleNamespace(digest="sha256:bad"))
    with pytest.raises(ValueError, match="exact sealed source-v1 corpus"):
        depth.build_depth_runtime_queue(
            candidate_path=CANDIDATE_PATH,
            translation_ledger_path=CONTENT / "successor-translation-ledger-v1.json",
            integrity_amendment_path=CONTENT / "successor-integrity-amendments-v1.json",
        )
