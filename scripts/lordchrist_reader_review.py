"""Build a blind, offline first-reading form or check an unsigned response. Never approve a release."""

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


def cards():
    result = []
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
            result.append(dict(id=key, text=body, options=[]))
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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", type=Path)
    args = parser.parse_args()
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
