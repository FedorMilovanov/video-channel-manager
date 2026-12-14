"""Offline first reading: build the form, check an unsigned response or verify source bytes. Never approve a release."""

import argparse
from datetime import datetime
import hashlib
import json
from pathlib import Path

from video_channel_manager.telegram_evidence import parse_evidence

ROOT = Path(__file__).resolve().parents[1]
RESERVE = ROOT / "docs/audits/2026-12-13-lordchrist-quote-reserve"
QUIZ = ROOT / "content/telegram/lordchrist/quiz/lordchrist-quiz-series-04-v2-runtime.json"
OUTPUT = ROOT / "operator-output/lordchrist-first-reading-v1.html"
SCHEMA = "lordchrist.first-reading.v1"


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def reserve_pairs():
    for name, expected in [
        ("evidence.json", "b65dd47e9d69881d537b25020c1e795c2c8a5984ebfdfcd3d44b313667c0fb12"),
        ("evidence-DEF.json", "63a0ff8336a7d78e0196ecc4774b152b2fa3a5acd872b09009d8c8b6cb2893f0"),
    ]:
        raw = (RESERVE / name).read_bytes()
        if sha(raw) != expected:
            raise ValueError("reserve evidence changed")
        for item in json.loads(raw)["cards"]:
            key = item["id"]
            preview = (RESERVE / f"{key}.md").read_bytes()
            body = preview.decode().split("\n\n")[0].replace("**", "")
            if sha(preview) != item["preview_sha256"] or sha(body.encode()) != item["translation_sha256"]:
                raise ValueError("preview changed")
            yield item, body


def verify_book(item, data):
    """Validate the full edition before interpreting its byte offsets. No text normalization."""
    mode = "raw"
    if sha(data) != item["file_sha256"] and item["id"] in ("B", "C"):
        # Some clients deliver these two ISO-8859-1 books transcoded to UTF-8.
        data = data.decode("utf-8").encode("latin-1")
        mode = "restored_latin1"
    blob = hashlib.sha1(f"blob {len(data)}\0".encode() + data, usedforsecurity=False).hexdigest()
    if sha(data) != item["file_sha256"] or blob != item["git_blob"]:
        raise ValueError("edition mismatch")
    start, end = item["byte_start"], item["byte_end_exclusive"]
    span = item["source_span"].encode()
    if not (0 <= start < end <= len(data)) or data[start:end] != span or sha(span) != item["span_sha256"]:
        raise ValueError("span mismatch")
    if data.find(span) != start or data.rfind(span) != start:
        raise ValueError("ambiguous span")
    first = data.count(b"\n", 0, start) + 1
    last = data.count(b"\n", 0, end - 1) + 1
    if not item["source_url"].endswith(f"#L{first}-L{last}"):
        raise ValueError("line mismatch")
    return f"{item['id']} {mode} bytes={len(data)} lines={first}-{last} span_sha256={sha(span)}"


def verify_books(directory):
    results = []
    for key, (item, _) in zip("ABCDEF", reserve_pairs(), strict=True):
        if item["id"] != key:
            raise ValueError("unexpected reserve order")
        path = directory / (item["id"] + ".txt")
        if path.is_symlink() or not path.is_file():
            raise ValueError(f"{item['id']}: regular file required")
        with path.open("rb") as stream:
            data = stream.read(1_000_001)
        if len(data) > 1_000_000:
            raise ValueError(f"{item['id']}: oversized book")
        try:
            results.append(verify_book(item, data))
        except ValueError as exc:
            raise ValueError(f"{item['id']}: invalid edition or excerpt") from exc
    return results


def cards():
    result = [dict(id=item["id"], text=body, options=[]) for item, body in reserve_pairs()]
    raw = QUIZ.read_bytes().replace(b"\r\n", b"\n")
    if sha(raw) != "0cc4b177ff46509016e6323d1afad79141f42130e417bd12c32d124d6cb39fbc":
        raise ValueError("quiz evidence changed")
    items = {i["publication_id"]: i["payload"] for i in json.loads(raw)["items"]}
    for key, suffix in [("Q1", "melchizedek-greater"), ("Q2", "one-sacrifice")]:
        poll = items["lordchrist-quiz-s04-" + suffix]
        result.append(dict(id=key, text=poll["question"], options=poll["options"]))
    for card in result:
        card["sha256"] = sha(json.dumps(card, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode())
    return result


def render():
    data = json.dumps(dict(schema=SCHEMA, cards=cards()), ensure_ascii=False).replace("<", r"\u003c")
    return Path(__file__).with_suffix(".html").read_text(encoding="utf-8").replace("@@DATA@@", data).encode()


def filled(text):
    return isinstance(text, str) and bool(text.strip()) and len(text.encode("utf-16-le")) <= 4000


def check(raw):
    doc = parse_evidence(raw)
    if (
        not isinstance(doc, dict)
        or doc.keys() != {"schema", "reader", "saved_at", "answers"}
        or doc["schema"] != SCHEMA
    ):
        raise ValueError("wrong form")
    if not filled(doc["reader"]) or not isinstance(doc["saved_at"], str) or not doc["saved_at"].endswith("Z"):
        raise ValueError("missing reader or date")
    datetime.strptime(doc["saved_at"], "%Y-%m-%dT%H:%M:%S.%f%z")
    expected = cards()
    if not isinstance(doc["answers"], list) or len(doc["answers"]) != len(expected):
        raise ValueError("incomplete response")
    for card, answer in zip(expected, doc["answers"], strict=True):
        if not isinstance(answer, dict) or answer.keys() != {"id", "sha256", "choice", "reason", "difficulty"}:
            raise ValueError("invalid fields")
        choices = ["1", "2", "3", "4", "unclear"] if card["options"] else [None]
        if (
            answer["id"] != card["id"]
            or answer["sha256"] != card["sha256"]
            or answer["choice"] not in choices
            or not filled(answer["reason"])
            or not filled(answer["difficulty"])
        ):
            raise ValueError("invalid response")


SIX = RESERVE.parent / "2026-12-14-lordchrist-reading-six"
SECOND = RESERVE.parent / "2026-12-14-lordchrist-quote-reserve-v2"


def six_forms():
    """Build two separate views of the frozen mixed-revision set, never a release."""
    manifest = (SIX / "evidence.json").read_bytes()
    sources = (SECOND / "evidence.json").read_bytes()
    if (
        sha(manifest) != "572eb933dd05c2b827dceeb4580e2910de788a4780284db26c54a3aca37d0cfc"
        or sha(sources) != "f24f548072942a9817f9bc1e0b53ee68bc36c30fc364cea5708af2fc4a0b785e"
    ):
        raise ValueError("reading manifest changed")
    packet = json.loads(manifest)
    reader, editor = [], []
    for card, origin in zip(packet["cards"], json.loads(sources)["cards"], strict=True):
        key = card["id"]
        folder = SIX if card["revision"] == 3 else SECOND
        preview = (folder / f"{key}.md").read_bytes()
        body, credit, _ = preview.decode().split("\n\n")
        text = body.replace("**", "")
        if (
            origin["id"] != key
            or origin["span_sha256"] != card["source_span_sha256"]
            or origin["preview_sha256"] != card["v2_preview_sha256"]
            or sha(preview) != card["preview_sha256"]
            or sha(text.encode()) != card["translation_sha256"]
        ):
            raise ValueError("reading card changed")
        visible = dict(id=key, text=text, sha256=card["translation_sha256"])
        reader.append(visible)
        editor.append(
            dict(
                **visible,
                credit=credit.removeprefix("*— ").removesuffix("*"),
                revision=card["revision"],
                source=origin["source_span"],
                note=card["note"],
            )
        )
    for suffix, rows in [("", reader), ("_review", editor)]:
        template = Path(__file__).with_name(f"lordchrist_reading_six{suffix}.html").read_text(encoding="utf-8")
        data = json.dumps(dict(schema=packet["schema"], cards=rows), ensure_ascii=False).replace("<", r"\u003c")
        yield (
            "lordchrist-reading-six" + ("-review" if suffix else "") + ".html",
            template.replace("@@DATA@@", data).encode(),
        )


def export_six():
    forms = dict(six_forms())
    if [sha(data) for data in forms.values()] != [
        "bb379afaef01f921b1ed5e41928b14765b81681fadf5652a235a8346cbe46c73",
        "8b5b8ef202387abfd7386810a1ce2d7dd21b1fd0026b614f520697d56b9e7964",
    ]:
        raise ValueError("reading form changed")
    folder = OUTPUT.parent
    folder.mkdir(exist_ok=True)
    for name, data in forms.items():
        path = folder / name
        if path.is_symlink() or (path.exists() and path.read_bytes() != data):
            raise ValueError("different local file; preserve it before rebuilding")
    for name, data in forms.items():
        path = folder / name
        if not path.exists():
            with path.open("xb") as stream:
                stream.write(data)
        if path.read_bytes() != data:
            raise ValueError("output mismatch")
    for name, data in forms.items():
        print(f"HOLD {folder / name} sha256={sha(data)}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", type=Path)
    mode.add_argument("--verify-books", type=Path, help="Local directory containing A.txt through F.txt")
    mode.add_argument("--six", action="store_true", help="Build the six-quote reader and local editor pages (no Quiz)")
    args = parser.parse_args()
    if args.six:
        try:
            export_six()
        except (OSError, ValueError) as exc:
            parser.error(f"{exc}. HOLD.")
        return
    if args.verify_books is not None:
        try:
            results = verify_books(args.verify_books)
        except OSError:
            parser.error("Cannot read local editions. HOLD.")
        except ValueError as exc:
            parser.error(f"{exc}. HOLD.")
        print(*results, "6/6 SOURCE_BYTES_ONLY rights_unverified HOLD", sep="\n")
        return
    if args.check is not None:
        try:
            with args.check.open("rb") as stream:
                raw = stream.read(256001)
            if len(raw) > 256000:
                raise ValueError("oversized response")
            check(raw.decode())
        except (ValueError, OSError, RecursionError):
            parser.error("Invalid or incomplete first reading. HOLD.")
        print(f"8/8 STRUCTURE_ONLY sha256={sha(raw)} identity_unverified HOLD")
        return
    data = render()
    OUTPUT.parent.mkdir(exist_ok=True)
    if sha(data) != "9dde0b4f6a84c112aee39916eba8e7c69e94d870fd93931903b62ef57fc6413f":
        raise ValueError("first-reading form changed")
    if not OUTPUT.exists() or OUTPUT.read_bytes() != data:
        with OUTPUT.open("xb") as stream:
            stream.write(data)
    print(f"HOLD {OUTPUT} sha256={sha(data)}")


if __name__ == "__main__":
    main()
