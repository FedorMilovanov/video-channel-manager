#!/usr/bin/env python3
"""Rebuild the sealed @hymnsforgod Christmas-cycle release from its post sources.

Why this exists
---------------
The live lane consumes
``content/telegram/hymnsforgod/cycle-2027-01-redated/release-2027.json``. Every item carries
``source_sha256``, the provider payload hash and the exact HTML proof (``html_text``,
``expected_plain_text``, ``expected_entities``), and the whole queue carries a digest that
``.github/workflows/hymnsforgod-scheduled-poster.yml`` asserts before anything is dispatched.
That means a post may not be edited by hand: the seal stops matching and the lane refuses to
publish. The seal has to be rebuilt with the same code the transport uses, so this script calls
``render_message_payload`` — the one function that produces the provider payload — instead of
re-deriving hashes.

Determinism is proved, not assumed: ``--verify`` rebuilds the committed release from the committed
posts and compares the result with the file. The rebuild of the release that is live today matches
both the reviewed candidate digest and the authorized digest, so a green ``--verify`` means the tool
is producing exactly what the reviewed pipeline produced.

Modes
-----
``--verify``
    Rebuild in memory, compare with the committed release files. Exit 1 on drift. No writes.
``--write``
    Rewrite the release files (posts, source hashes, payloads) and the manifest post digests.
    The result is **unauthorized**: an authorized release needs a review event, which is a separate
    decision (see ``--authorize``).
``--authorize --reviewed-by NAME [--reviewed-at ISO]``
    The same rebuild, then re-seal as an authorized release and update the manifest release digests
    plus ``RELEASE_DIGEST`` in the poster workflow. Only run this when the owner has signed off.
``--redate +Nd``
    Shift every slot by N days (timezone-aware, same local time) before sealing. Used when the
    freshness window (the poster refuses a slot whose authorization is older than 360 minutes)
    would elapse before the first dispatch.

Example
-------
    python3 scripts/rebuild_hymnsforgod_cycle_release.py --verify
    python3 scripts/rebuild_hymnsforgod_cycle_release.py --write --authorize \\
        --reviewed-by owner-authorized-arena-session --redate +1d
"""

from __future__ import annotations

import argparse
import hashlib
import json
import pathlib
import re
import sys
from datetime import UTC, datetime, timedelta

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from video_channel_manager.telegram_channel_profile import TelegramChannelProfile  # noqa: E402
from video_channel_manager.telegram_multichannel_release import (  # noqa: E402
    GenericReleaseQueue,
    load_release,
)
from video_channel_manager.telegram_html_entities import parse_telegram_html  # noqa: E402
from video_channel_manager.telegram_multichannel_transport import (  # noqa: E402
    render_message_payload,
    render_rich_media_message_payload,
    render_rich_message_payload,
    rich_media_ref_from_path,
)

CYCLE_DIRS = (
    ROOT / "content/telegram/hymnsforgod/cycle-2027-01-christmas",
    ROOT / "content/telegram/hymnsforgod/cycle-2027-01-redated",
)
POSTS_DIR = CYCLE_DIRS[0] / "posts"
LIVE_RELEASE = CYCLE_DIRS[1] / "release-2027.json"
PROFILE_PATH = ROOT / "content/telegram/channels/hymnsforgod.json"
WORKFLOW = ROOT / ".github/workflows/hymnsforgod-scheduled-poster.yml"

BOOKKEEPING = (
    "schema_name",
    "schema_version",
    "release_id",
    "project_key",
    "channel_username",
    "profile_sha256",
    "timezone",
    "daily_verified_limit",
    "target_binding_sha256",
    "chat_id",
    "bot_id",
    "bot_username",
    "reviewed_publication_id",
)


def sha256_bytes(raw: bytes) -> str:
    return "sha256:" + hashlib.sha256(raw).hexdigest()


def load_json(path: pathlib.Path):
    return json.loads(path.read_text(encoding="utf-8"))


def dump_json(path: pathlib.Path, payload) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def post_paths() -> dict[str, pathlib.Path]:
    manifest = load_json(CYCLE_DIRS[0] / "manifest.json")
    return {entry["publication_id"]: ROOT / entry["path"] for entry in manifest["posts"]}


def build_items(base_release: dict, redate_days: int = 0) -> list[dict]:
    profile = TelegramChannelProfile.model_validate(load_json(PROFILE_PATH))
    paths = post_paths()
    items: list[dict] = []
    for item in base_release["items"]:
        publication_id = item["publication_id"]
        raw = paths[publication_id].read_bytes()
        post = json.loads(raw)
        html_text = post["telegram_html_text"]
        if "<p>" not in html_text:
            html_text = html_text.replace("<br>", "\n")
        media_specs = post.get("telegram_rich_media") or []
        if media_specs:
            media = tuple(
                rich_media_ref_from_path(spec["media_id"], spec["media_path"], root=ROOT).model_copy(
                    update={"media_path": spec["media_path"]}
                )
                for spec in media_specs
            )
            payload = render_rich_media_message_payload(
                profile, publication_id=publication_id, html_text=html_text, media=media
            )
        else:
            plain_text, _ = parse_telegram_html(html_text)
            if len(plain_text) > 4096:
                payload = render_rich_message_payload(profile, publication_id=publication_id, html_text=html_text)
            else:
                payload = render_message_payload(profile, publication_id=publication_id, html_text=html_text)
        scheduled_at = item["scheduled_at"]
        if redate_days:
            stamp = datetime.fromisoformat(scheduled_at) + timedelta(days=redate_days)
            scheduled_at = stamp.isoformat()
        items.append(
            {
                "sequence": item["sequence"],
                "publication_id": publication_id,
                "scheduled_at": scheduled_at,
                "source_sha256": sha256_bytes(raw),
                "payload": payload.model_dump(mode="json"),
            }
        )
    return items


def build_release(
    base_release: dict,
    *,
    posted_by: str | None = None,
    reviewed_at: datetime | None = None,
    redate_days: int = 0,
) -> GenericReleaseQueue:
    document = {key: base_release[key] for key in BOOKKEEPING}
    document["items"] = build_items(base_release, redate_days=redate_days)
    document["release_authorized"] = False
    document["reviewed_candidate_sha256"] = None
    document["reviewed_by"] = None
    document["reviewed_at"] = None
    candidate = GenericReleaseQueue.model_validate(document)
    if posted_by is None:
        return candidate
    authorized = candidate.model_dump(mode="json")
    authorized["release_authorized"] = True
    authorized["reviewed_candidate_sha256"] = candidate.candidate_digest()
    authorized["reviewed_by"] = posted_by
    authorized["reviewed_at"] = (reviewed_at or datetime.now(UTC)).isoformat()
    return GenericReleaseQueue.model_validate(authorized)


TAIL_REVIEW_DIR = LIVE_RELEASE.parent.parent / "cycle-2027-01-review"
PREDECESSOR_DIGEST = "sha256:fa9fb7f33adba9bc13011f0991ee0964faa335146bd5f32acda7a7e70686b142"
TAIL_IDS = ("hymnsforgod-o-little-town", "hymnsforgod-angels-we-have-heard", "hymnsforgod-joy-to-the-world")


def build_tail_review() -> GenericReleaseQueue:
    """Render the three January drafts offline, preserving the existing seal and all historical IDs.

    This candidate cannot initialize a ledger. Activation needs an explicit reviewed transition
    with a fresh check of the protected predecessor. Never replace the live file in place.
    """
    base = load_release(TAIL_REVIEW_DIR / "predecessor-2026-12-28.json")
    if base.digest != PREDECESSOR_DIGEST or tuple(i.publication_id for i in base.items[3:]) != TAIL_IDS:
        raise ValueError("review snapshot no longer matches the original six-card release")
    if TAIL_REVIEW_DIR.is_symlink() or {p.stem for p in TAIL_REVIEW_DIR.glob("*.html")} != set(TAIL_IDS):
        raise ValueError("unexpected review inventory")
    profile = TelegramChannelProfile.model_validate(load_json(PROFILE_PATH))
    items = []
    for sequence, item in enumerate(base.items[3:], start=1):
        path = TAIL_REVIEW_DIR / (item.publication_id + ".html")
        if path.is_symlink():
            raise ValueError("redirected review article")
        raw = path.read_bytes()
        html_text = raw.decode("utf-8").strip()
        media = tuple(
            rich_media_ref_from_path(m.media_id, m.media_path, root=ROOT).model_copy(
                update={"media_path": m.media_path}
            )
            for m in item.payload.media
        )
        if media != item.payload.media:
            raise ValueError("review media no longer matches the original")
        payload = render_rich_media_message_payload(
            profile, publication_id=item.publication_id, html_text=html_text, media=media
        )
        items.append(
            dict(
                sequence=sequence,
                publication_id=item.publication_id,
                scheduled_at=item.scheduled_at,
                source_sha256=sha256_bytes(raw),
                payload=payload,
            )
        )
    doc = base.model_dump(mode="json", include=set(BOOKKEEPING))
    doc.update(
        release_id="hymns-cycle-2027-01-tail-review-v1",
        items=items,
        release_authorized=False,
        reviewed_publication_id=None,
        reviewed_candidate_sha256=None,
        reviewed_by=None,
        reviewed_at=None,
    )
    return GenericReleaseQueue.model_validate(doc)


def verify() -> int:
    """Rebuild the committed releases from the committed posts and compare."""
    failures = 0
    for directory in CYCLE_DIRS:
        committed = load_json(directory / "release-2027.json")
        queue = load_release(directory / "release-2027.json")
        rebuilt = build_release(
            committed, posted_by=committed["reviewed_by"], reviewed_at=datetime.fromisoformat(committed["reviewed_at"])
        )
        if rebuilt.digest != queue.digest:
            failures += 1
            print(f"DRIFT {directory.name}: rebuilt {rebuilt.digest} != committed {queue.digest}")
            for expected, actual in zip(queue.items, rebuilt.items, strict=False):
                if expected.payload.provider_payload_sha256 != actual.payload.provider_payload_sha256:
                    print(f"  payload differs: {expected.publication_id}")
                if expected.source_sha256 != actual.source_sha256:
                    print(f"  source differs: {expected.publication_id}")
        else:
            print(f"OK    {directory.name}: {queue.digest}")
    return 1 if failures else 0


def write(state: GenericReleaseQueue, *, authorize: bool) -> None:
    for directory in CYCLE_DIRS:
        dump_json(directory / "release-2027.json", state.model_dump(mode="json"))
        manifest = load_json(directory / "manifest.json")
        paths = {entry["publication_id"]: ROOT / entry["path"] for entry in manifest["posts"]}
        for entry in manifest["posts"]:
            entry["sha256"] = sha256_bytes(paths[entry["publication_id"]].read_bytes())
        manifest["release"]["candidate_digest"] = state.candidate_digest()
        manifest["release"]["digest"] = state.digest if authorize else None
        dump_json(directory / "manifest.json", manifest)
        print(f"wrote {directory.name}/release-2027.json")
    if authorize:
        text = WORKFLOW.read_text(encoding="utf-8")
        updated, count = re.subn(r"(RELEASE_DIGEST: )sha256:[0-9a-f]{64}", rf"\g<1>{state.digest}", text)
        if not count:
            raise SystemExit("poster workflow does not declare RELEASE_DIGEST")
        WORKFLOW.write_text(updated, encoding="utf-8")
        print(f"updated {count} RELEASE_DIGEST entries in {WORKFLOW.relative_to(ROOT)}")
    print(f"candidate digest: {state.candidate_digest()}")
    print(f"release digest:   {state.digest if authorize else '(unauthorized)'}")


def parse_redate(value: str) -> int:
    match = re.fullmatch(r"([+-]\d+)d", value.strip())
    if not match:
        raise argparse.ArgumentTypeError("expected a day offset such as +1d or -2d")
    return int(match.group(1))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument(
        "--review-tail", action="store_true", help="print the unsigned January candidate to stdout only"
    )
    parser.add_argument("--verify", action="store_true", help="compare a rebuild with what is committed")
    parser.add_argument("--write", action="store_true", help="rewrite the release files and manifest digests")
    parser.add_argument("--authorize", action="store_true", help="re-seal as an authorized release")
    parser.add_argument("--reviewed-by", help="who authorized the re-seal (required with --authorize)")
    parser.add_argument("--reviewed-at", help="ISO timestamp of the review; defaults to now (UTC)")
    parser.add_argument("--redate", type=parse_redate, default=0, help="shift every slot, e.g. +1d")
    args = parser.parse_args(argv)

    if args.review_tail:
        if args.write or args.verify or args.authorize or args.reviewed_by or args.reviewed_at or args.redate:
            parser.error("--review-tail is a standalone read-only operation")
        print(build_tail_review().model_dump_json(indent=2))
        return 0
    if args.verify:
        return verify()
    if not args.write and not args.authorize:
        parser.error("choose --verify, --write or --authorize")
    if args.authorize and not args.reviewed_by:
        parser.error("--authorize requires --reviewed-by")

    base = load_json(LIVE_RELEASE)
    reviewed_at = datetime.fromisoformat(args.reviewed_at) if args.reviewed_at else None
    state = build_release(
        base,
        posted_by=args.reviewed_by if args.authorize else None,
        reviewed_at=reviewed_at,
        redate_days=args.redate,
    )
    write(state, authorize=args.authorize)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
