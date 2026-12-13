"""First reading must not disclose the key or turn unsigned feedback into approval."""

import json
import shutil
import sys

import pytest

from scripts import lordchrist_reader_review as review


def test_blind_form_contains_only_visible_text_and_ordered_options():
    page = review.render().decode()
    assert "default-src 'none'" in page and "form-action 'none'" in page
    for token in ("https:", "correct_option", "explanation", "publication_id", "source_span", "fetch(", "localStorage"):
        assert token not in page
    data = json.loads(page.split('id="material">')[1].split("</script>")[0])
    cards = data["cards"]
    assert data == {"schema": review.SCHEMA, "cards": review.cards()}
    assert [row["id"] for row in cards] == [*"ABCDEF", "Q1", "Q2"]
    for row in cards:
        assert row.keys() == {"id", "text", "options", "sha256"}
        visible = {k: v for k, v in row.items() if k != "sha256"}
        assert row["sha256"] == review.sha(
            json.dumps(visible, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
        )
    for row in cards[:6]:
        preview = (review.RESERVE / (row["id"] + ".md")).read_text(encoding="utf-8")
        body, credit, tags = preview.split("\n\n")
        assert row["text"] == body.replace("**", "") and not row["options"]
        assert credit.strip("*") not in page and tags.strip() not in page
    items = json.loads(review.QUIZ.read_bytes())["items"]
    for row, suffix in zip(cards[6:], ["melchizedek-greater", "one-sacrifice"], strict=True):
        (poll,) = [i["payload"] for i in items if i["publication_id"].endswith(suffix)]
        assert row["text"] == poll["question"] and row["options"] == poll["options"]
        assert poll["explanation"] not in page


@pytest.mark.parametrize("source", ["B.md", "evidence-DEF.json", "quiz"])
def test_source_drift_stops_render(monkeypatch, tmp_path, source):
    monkeypatch.setattr(review, "RESERVE", shutil.copytree(review.RESERVE, tmp_path / "pack"))
    if source == "quiz":
        monkeypatch.setattr(review, "QUIZ", review.RESERVE / source)
    (review.RESERVE / source).write_bytes(b"changed")
    with pytest.raises(ValueError, match="changed"):
        review.render()


@pytest.fixture
def response():
    answers = [
        dict(
            id=c["id"],
            sha256=c["sha256"],
            choice="unclear" if c["options"] else None,
            reason="synthetic",
            difficulty="ясно",
        )
        for c in review.cards()
    ]
    answers[-1]["choice"] = "4"
    return dict(schema=review.SCHEMA, reader="test", saved_at="2026-12-13T20:00:00.000Z", answers=answers)


@pytest.mark.parametrize(
    "field,value",
    [
        ("id", "A"),
        ("sha256", "stale"),
        ("reason", "  "),
        ("difficulty", None),
        ("choice", True),
        ("choice", "5"),
        ("approved", True),
    ],
)
def test_wrong_fields(response, field, value):
    response["answers"][-1][field] = value
    with pytest.raises(ValueError):
        review.check(json.dumps(response))


def test_missing_or_duplicate(response):
    raw = json.dumps(response)
    with pytest.raises(ValueError):
        review.check('{"reader":"other",' + raw[1:])
    response["answers"].pop()
    with pytest.raises(ValueError):
        review.check(json.dumps(response))


def test_cli_no_overwrite_or_identity_claim(response, tmp_path, monkeypatch, capsys):
    output = tmp_path / "reader.html"
    monkeypatch.setattr(review, "OUTPUT", output)
    monkeypatch.setattr(sys, "argv", ["reader"])
    review.main()
    assert output.read_bytes() == review.render()
    output.write_bytes(b"keep")
    with pytest.raises(FileExistsError):
        review.main()
    assert output.read_bytes() == b"keep"
    path = tmp_path / "answer.json"
    monkeypatch.setattr(sys, "argv", ["reader", "--check", str(path)])
    path.write_text(json.dumps(response), encoding="utf-8")
    review.main()
    report = capsys.readouterr().out
    assert "STRUCTURE_ONLY" in report and "identity_unverified HOLD" in report and "synthetic" not in report
    for raw in (b"{", b" " * 256001):
        path.write_bytes(raw)
        with pytest.raises(SystemExit, match="2"):
            review.main()
