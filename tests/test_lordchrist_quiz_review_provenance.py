from __future__ import annotations

import base64
from copy import deepcopy

import pytest

from video_channel_manager.lordchrist_quiz_review_provenance import REPO, verify_quiz_review_provenance

SHA = "a" * 40
SERIES = "lordchrist-quiz-series-05"
SOURCE = b'{"series_id":"lordchrist-quiz-series-05"}\n'
URL = f"https://github.com/{REPO}/pull/123#pullrequestreview-456"


def evidence() -> dict[str, object]:
    return {
        "/pulls/123": {
            "number": 123,
            "changed_files": 1,
            "state": "closed",
            "merged": True,
            "head": {"sha": SHA, "repo": {"full_name": REPO}},
            "base": {"ref": "main", "repo": {"full_name": REPO}},
            "user": {"login": "preparer"},
        },
        "/pulls/123/reviews?per_page=100": [
            {
                "id": 456,
                "state": "APPROVED",
                "commit_id": SHA,
                "submitted_at": "2026-12-20T12:00:00Z",
                "author_association": "COLLABORATOR",
                "user": {"login": "reviewer", "type": "User"},
            }
        ],
        "/pulls/123/files?per_page=100": [
            {"filename": f"content/telegram/lordchrist/quiz/{SERIES}.json", "status": "added"}
        ],
        f"/contents/content/telegram/lordchrist/quiz/{SERIES}.json?ref={SHA}": {
            "type": "file",
            "encoding": "base64",
            "path": f"content/telegram/lordchrist/quiz/{SERIES}.json",
            "content": base64.b64encode(SOURCE).decode(),
        },
    }


def run(data: dict[str, object], *, source: bytes = SOURCE, token: str = "test") -> list[str]:
    calls: list[str] = []

    def get(path: str, supplied: str) -> object:
        assert supplied == "test"
        calls.append(path)
        return data[path]

    verify_quiz_review_provenance(
        series_id=SERIES,
        series_bytes=source,
        item_reviews=[{"review_url": URL, "reviewed_by": "reviewer"}] * 8,
        token=token,
        github_get=get,
    )
    return calls


def test_exact_merged_independent_review_binds_full_series_and_deduplicates_reads() -> None:
    assert len(run(evidence())) == 4


@pytest.mark.parametrize(
    "field, value",
    [
        ("state", "open"),
        ("merged", False),
        ("number", 999),
        ("user", {"login": "reviewer"}),
        ("base", {"ref": "other", "repo": {"full_name": REPO}}),
        ("head", {"sha": SHA, "repo": {"full_name": "fork/repo"}}),
    ],
)
def test_rejects_unmerged_wrong_target_or_nonindependent_pr(field: str, value: object) -> None:
    data = evidence()
    pr = data["/pulls/123"]
    assert isinstance(pr, dict)
    pr[field] = value
    with pytest.raises(ValueError):
        run(data)


@pytest.mark.parametrize(
    "field, value",
    [
        ("state", "CHANGES_REQUESTED"),
        ("commit_id", "b" * 40),
        ("user", {"login": "reviewer", "type": "Bot"}),
        ("author_association", "NONE"),
        ("submitted_at", None),
        ("id", True),
    ],
)
def test_rejects_unapproved_stale_bot_or_invalid_review(field: str, value: object) -> None:
    data = evidence()
    reviews = data["/pulls/123/reviews?per_page=100"]
    assert isinstance(reviews, list)
    reviews[0][field] = value
    with pytest.raises(ValueError):
        run(data)


def test_later_review_supersedes_approval_and_large_inventory_is_unknown() -> None:
    data = evidence()
    reviews = data["/pulls/123/reviews?per_page=100"]
    assert isinstance(reviews, list)
    later = deepcopy(reviews[0])
    later.update(id=457, state="CHANGES_REQUESTED")
    reviews.append(later)
    with pytest.raises(ValueError):
        run(data)
    data = evidence()
    data["/pulls/123/reviews?per_page=100"] = [{}] * 100
    with pytest.raises(ValueError, match="incomplete"):
        run(data)


def test_later_comment_does_not_revoke_exact_approval() -> None:
    data = evidence()
    reviews = data["/pulls/123/reviews?per_page=100"]
    assert isinstance(reviews, list)
    comment = deepcopy(reviews[0])
    comment.update(id=457, state="COMMENTED")
    reviews.append(comment)
    assert len(run(data)) == 4


@pytest.mark.parametrize("state", ["CHANGES_REQUESTED", "DISMISSED", "UNKNOWN"])
def test_later_decisive_or_unknown_review_blocks_even_after_comment(state: str) -> None:
    data = evidence()
    reviews = data["/pulls/123/reviews?per_page=100"]
    assert isinstance(reviews, list)
    later = deepcopy(reviews[0])
    later.update(id=457, state=state)
    reviews.append(later)
    comment = deepcopy(reviews[0])
    comment.update(id=458, state="COMMENTED")
    reviews.append(comment)
    with pytest.raises(ValueError):
        run(data)


def test_changed_source_and_missing_token_fail_closed() -> None:
    with pytest.raises(ValueError, match="differs"):
        run(evidence(), source=SOURCE + b" ")
    with pytest.raises(ValueError, match="token"):
        run(evidence(), token="")


def test_review_must_cover_exact_series_file() -> None:
    data = evidence()
    data["/pulls/123/files?per_page=100"] = [{"filename": "unrelated.md", "status": "modified"}]
    with pytest.raises(ValueError, match="not part"):
        run(data)
    data["/pulls/123/files?per_page=100"] = [{}] * 100
    with pytest.raises(ValueError, match="incomplete"):
        run(data)


def test_future_series_invokes_real_provenance_after_structural_review(
    tmp_path: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    import json
    from pathlib import Path

    from video_channel_manager import lordchrist_quiz as quiz

    assert isinstance(tmp_path, Path)
    original = quiz.load_quiz_series(quiz.series_spec_path("lordchrist-quiz-series-04"))
    series = original.model_copy(update={"series_id": SERIES})
    source_path = tmp_path / f"{SERIES}.json"
    source_path.write_text(series.model_dump_json(indent=2) + "\n", encoding="utf-8")
    fields = (
        "scripture_context_checked",
        "russian_reader_checked",
        "single_correct_answer_checked",
        "three_distractors_checked",
        "post_vote_explanation_checked",
    )
    reviews = [
        {
            "publication_id": item.publication_id,
            "source_sha256": quiz.spec_source_sha256(item),
            "status": "approved",
            "reviewer_type": "human",
            "prepared_by": "preparer",
            "reviewed_by": "reviewer",
            "review_url": URL,
            **dict.fromkeys(fields, True),
        }
        for item in series.items
    ]
    (tmp_path / f"{SERIES}-editorial-signoff.json").write_text(
        json.dumps({"series_id": SERIES, "approval_state": "independent_human_approved", "items": reviews}),
        encoding="utf-8",
    )
    monkeypatch.setattr(quiz, "QUIZ_DIR", tmp_path)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    with pytest.raises(ValueError, match="remains on HOLD"):
        quiz.require_future_series_editorial_signoff(series)
    captured: list[dict[str, object]] = []
    monkeypatch.setenv("GITHUB_TOKEN", "test")
    monkeypatch.setattr(quiz, "verify_quiz_review_provenance", lambda **kwargs: captured.append(kwargs))
    quiz.require_future_series_editorial_signoff(series)
    assert captured[0]["series_bytes"] == source_path.read_bytes()
    assert captured[0]["item_reviews"] == reviews
    assert captured[0]["token"] == "test"


def test_review_proof_change_does_not_open_future_release_or_payload_boundary() -> None:
    from video_channel_manager import lordchrist_quiz as quiz
    from video_channel_manager.telegram_editorial_hold import (
        EditorialExecutionHold,
        require_execution_not_held,
        require_quiz_target_not_held,
    )

    original = quiz.load_quiz_release(quiz.series_runtime_path("lordchrist-quiz-series-04"))
    future = original.model_copy(update={"release_id": f"{SERIES}-v1"})
    with pytest.raises(EditorialExecutionHold):
        require_execution_not_held(future)
    payload = original.items[0].payload.model_copy(update={"publication_id": "lordchrist-quiz-s05-not-approved"})
    with pytest.raises(EditorialExecutionHold):
        require_quiz_target_not_held(
            channel_username="@lordchrist", chat_id=original.chat_id, poll_type="quiz", payload=payload
        )


def test_github_evidence_adapter_denies_bad_paths_and_never_follows_redirects(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import io

    from video_channel_manager import lordchrist_quiz_review_provenance as proof

    with pytest.raises(ValueError, match="safe path"):
        proof.github_evidence_get("/../other", "test")
    with pytest.raises(ValueError, match="credentials"):
        proof.github_evidence_get("/pulls/1", "")

    class Response(io.BytesIO):
        def __enter__(self) -> Response:
            return self

        def __exit__(self, *args: object) -> None:
            self.close()

    class Opener:
        def open(self, request: object, timeout: int) -> Response:
            assert request.full_url == proof.API_ROOT + "/pulls/123"  # type: ignore[attr-defined]
            assert timeout == 30
            return Response(b'{"ok":true}')

    handlers: list[object] = []

    def build(*args: object) -> Opener:
        handlers.extend(args)
        return Opener()

    monkeypatch.setattr(proof.urllib.request, "build_opener", build)
    assert proof.github_evidence_get("/pulls/123", "test") == {"ok": True}
    assert handlers[0].proxies == {}  # type: ignore[attr-defined]
    assert handlers[1].redirect_request(None, None, 302, "", {}, "https://evil.invalid") is None  # type: ignore[attr-defined]

    def fail(*args: object, **kwargs: object) -> object:
        raise OSError("secret-bearing details must not be printed")

    monkeypatch.setattr(Opener, "open", fail)
    with pytest.raises(ValueError, match="proof unavailable: OSError") as error:
        proof.github_evidence_get("/pulls/123", "test")
    assert "secret-bearing" not in str(error.value)
