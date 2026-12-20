"""First reading must not disclose the key or turn unsigned feedback into approval."""

import hashlib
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


def edition(key="A", prefix=b"one\r\n", span=b"two\r\nthree", suffix=b" end"):
    data = prefix + span + suffix
    item = dict(
        id=key,
        file_sha256=review.sha(data),
        git_blob=hashlib.sha1(f"blob {len(data)}\0".encode() + data, usedforsecurity=False).hexdigest(),
        source_span=span.decode(),
        byte_start=len(prefix),
        byte_end_exclusive=len(prefix + span),
        span_sha256=review.sha(span),
        source_url="book#L2-L3",
    )
    return item, data


@pytest.mark.parametrize("key", list("ABCDEF"))
def test_only_latin1_editions_allow_reversible_transport(key):
    item, data = edition(key, prefix=b"caf\xe9\r\n")
    assert " raw " in review.verify_book(item, data)
    transport = data.decode("latin-1").encode()
    if key in "BC":
        assert " restored_latin1 " in review.verify_book(item, transport)
    else:
        with pytest.raises(ValueError):
            review.verify_book(item, transport)
    for wrong in (transport + b"x", data.replace(b"\r\n", b"\n"), data[:-1], b"\xef\xbb\xbf" + data):
        with pytest.raises(ValueError):
            review.verify_book(item, wrong)


@pytest.mark.parametrize(
    "field,value",
    [
        ("byte_start", -1),
        ("byte_end_exclusive", 100),
        ("span_sha256", "bad"),
        ("file_sha256", "bad"),
        ("git_blob", "bad"),
        ("source_span", "other"),
        ("source_url", "book#L2-L4"),
    ],
)
def test_edition_and_span_identity(field, value):
    item, data = edition(prefix=b"\xef\xbb\xbfone\r\n", span="a—b\r\nc".encode())
    assert "lines=2-3" in review.verify_book(item, data)
    with pytest.raises(ValueError):
        review.verify_book({**item, field: value}, data)


def test_ambiguous_even_when_overlapping():
    item, data = edition(span=b"aaa", suffix=b"a")
    with pytest.raises(ValueError, match="ambiguous"):
        review.verify_book(item, data)


def test_books_cli_all_or_nothing(monkeypatch, tmp_path, capsys):
    pairs = []
    for key in "ABCDEF":
        item, data = edition(key)
        pairs.append((item, "preview"))
        (tmp_path / f"{key}.txt").write_bytes(data)
    monkeypatch.setattr(review, "reserve_pairs", lambda: pairs)
    monkeypatch.setattr(sys, "argv", ["reader", "--verify-books", str(tmp_path)])
    review.main()
    result = capsys.readouterr().out
    assert "6/6 SOURCE_BYTES_ONLY rights_unverified HOLD" in result and "three" not in result
    last = tmp_path / "F.txt"
    last.unlink()
    for bad in (None, b"x" * 1_000_001, b"wrong edition"):
        if bad:
            last.write_bytes(bad)
        with pytest.raises(SystemExit, match="2"):
            review.main()
        output = capsys.readouterr()
        assert not output.out and "F:" in output.err and "HOLD" in output.err
    sys.argv.extend(["--check", "sample.json"])
    with pytest.raises(SystemExit, match="2"):
        review.main()


def test_mixed_six_form_is_the_original_blind_handoff():
    pages = dict(review.six_forms())
    assert list(pages) == ["lordchrist-reading-six.html", "lordchrist-reading-six-review.html"]
    reader, editor = pages.values()
    assert review.sha(editor) == "8b5b8ef202387abfd7386810a1ce2d7dd21b1fd0026b614f520697d56b9e7964"
    assert review.sha(reader) == "bb379afaef01f921b1ed5e41928b14765b81681fadf5652a235a8346cbe46c73"
    for page in pages.values():
        assert b"default-src 'none'" in page and b"form-action 'none'" in page
        for unsafe in (b"fetch(", b"innerHTML", b"localStorage", b"https:", b"@@DATA@@"):
            assert unsafe not in page
    blind, full = [json.loads(page.split(b'id="material">')[1].split(b"</script>")[0]) for page in pages.values()]
    assert blind.keys() == full.keys() == {"schema", "cards"}
    meta = []
    manifest = json.loads((review.SIX / "evidence.json").read_bytes())
    assert manifest["status"] == "HOLD"
    for key, row, details, item in zip("ABCDEF", blind["cards"], full["cards"], manifest["cards"], strict=True):
        version = 3 if key in "ACE" else 2
        raw = (review.SECOND / (key + ".md")).read_bytes()
        assert review.sha(raw) == item["v2_preview_sha256"]
        assert item["independent_review"] is None and item["rights"] == "HOLD"
        assert details["revision"] == version
        assert details["source"] and details["note"] and details["credit"]
        assert review.sha(details["source"].encode()) == item["source_span_sha256"]
        assert row == {k: details[k] for k in ("id", "text", "sha256")}
        assert row["id"] == key and row["sha256"] == review.sha(row["text"].encode())
        assert not any(token in row["text"] for token in ("#", "*", "\n"))
        assert (row["text"] == raw.decode().split("\n\n")[0].replace("**", "")) == (version == 2)
        meta.append([key, version, row["sha256"]])
    assert (
        blind["schema"]
        == full["schema"]
        == "lordchrist.first-reading.set." + review.sha(json.dumps(meta, separators=(",", ":")).encode())
    )


def test_six_cli_preserves_both_outputs(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(review, "OUTPUT", tmp_path / "original.html")
    monkeypatch.setattr(sys, "argv", ["reader", "--six"])
    reader = tmp_path / "lordchrist-reading-six.html"
    editor = tmp_path / "lordchrist-reading-six-review.html"
    editor.write_bytes(b"local changes")
    with pytest.raises(SystemExit, match="2"):
        review.main()
    assert not reader.exists() and editor.read_bytes() == b"local changes"
    assert not capsys.readouterr().out
    editor.unlink()
    review.main()
    review.main()
    assert capsys.readouterr().out.count("HOLD") == 4
    for name, data in review.six_forms():
        assert (tmp_path / name).read_bytes() == data
    assert not review.OUTPUT.exists()
    sys.argv.append("--check")
    sys.argv.append("first-reading.json")
    with pytest.raises(SystemExit, match="2"):
        review.main()


@pytest.mark.parametrize("file", ["A.md", "C.md", "E.md", "evidence.json"])
def test_six_rejects_changed_inputs(monkeypatch, tmp_path, file):
    folder = tmp_path / "six"
    shutil.copytree(review.SIX, folder)
    monkeypatch.setattr(review, "SIX", folder)
    with (folder / file).open("ab") as f:
        f.write(b" ")
    with pytest.raises(ValueError, match="changed"):
        list(review.six_forms())
