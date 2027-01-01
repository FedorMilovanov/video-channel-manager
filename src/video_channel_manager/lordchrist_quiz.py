"""Reviewed one-off Bible-quiz lane for the @lordchrist channel.

A human-authored quiz spec (``content/telegram/lordchrist/quiz/<id>.json``)
is built into an immutable generic Telegram release whose single item is a
native ``sendPoll`` quiz payload. The committed ``<id>-runtime.json`` release
is the only execution authority: it must be review-authorized against the
exact channel profile and target binding, and the GitHub workflow drives the
canonical multichannel runtime (initialize -> prepare -> send-once ->
apply-outcome) against the durable ``state/lordchrist-telegram`` ledger.
This module never talks to the Telegram provider itself.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import unicodedata
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, model_validator

from video_channel_manager.telegram_channel_profile import TelegramChannelProfile, load_channel_profile
from video_channel_manager.telegram_evidence import parse_evidence
from video_channel_manager.telegram_editorial_hold import (
    EDITORIAL_HOLD_SERIES_IDS,
    RETIRED_ONE_OFF_IDS,
    RETIRED_SERIES_IDS,
    SEQUENTIAL_ROLLOUT_SERIES_IDS,
    SERIES04_SUCCESSOR_CANDIDATE_DIGEST,
    QuizRolloutExecution,
    require_execution_not_held,
    require_not_historical_quiz,
)
from video_channel_manager.telegram_multichannel_release import GenericReleaseItem, GenericReleaseQueue
from video_channel_manager.telegram_multichannel_state import (
    GenericLedgerEntry,
    GenericPublicationLedger,
    initialize_ledger,
    load_ledger,
    save_ledger,
    verify_ledger_against_release,
)
from video_channel_manager.lordchrist_quiz_trainer import render_quiz_trainer_explanation
from video_channel_manager.lordchrist_quiz_review_provenance import verify_quiz_review_provenance
from video_channel_manager.telegram_multichannel_transport import (
    GenericPollPayload,
    render_poll_payload,
    render_trainer_quiz_payload,
)
from video_channel_manager.telegram_release_review import authorize_release_candidate
from video_channel_manager.telegram_target_binding import TelegramTargetBinding, load_target_binding

ROOT = Path(__file__).resolve().parents[2]
QUIZ_DIR = ROOT / "content/telegram/lordchrist/quiz"
PROFILE_PATH = ROOT / "content/telegram/channels/lordchrist-rich.json"
BINDING_PATH = ROOT / "content/telegram/channels/lordchrist-target-binding.json"
STATE_LEDGER_PREFIX = "content/telegram/lordchrist/quiz"
_LEGACY_QUIZ_ITEM_PREFIXES = (
    "lordchrist-quiz-s01-",
    "lordchrist-quiz-s02-",
    "lordchrist-quiz-s03-",
    "lordchrist-quiz-s04-",
)
# Frozen evidence is still loadable for historical tests and the verified
# 2026-10-29 manual canary. It is NOT an executable/current release source.
ARCHIVED_QUIZ_DIR = QUIZ_DIR / "archived-old-queues"


class LordchristQuizSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_name: Literal["video-channel-manager.lordchrist-quiz-spec"]
    schema_version: Literal[1]
    publication_id: str = Field(pattern=r"^lordchrist-quiz-[a-z0-9][a-z0-9-]{3,80}$")
    title: str = Field(min_length=3, max_length=120)
    question: str = Field(min_length=10, max_length=300)
    options: tuple[str, ...] = Field(min_length=2, max_length=10)
    correct_option_index: int = Field(ge=0)
    explanation: str = Field(min_length=10, max_length=200)
    scripture_references: tuple[str, ...] = Field(default=(), max_length=8)
    historical_references: tuple[str, ...] = Field(default=(), max_length=8)
    scheduled_at: datetime
    hashtags: str = Field(default="", max_length=120)
    layout: Literal["v1", "v2"] = "v1"
    trainer_cta: bool = False

    @model_validator(mode="after")
    def validate_quiz(self) -> "LordchristQuizSpec":
        if self.scheduled_at.tzinfo is None:
            raise ValueError("quiz scheduled_at must be timezone-aware")
        if self.layout == "v1" and not self.hashtags.strip():
            raise ValueError("layout v1 quiz specs require hashtags")
        if not self.scripture_references and not self.historical_references:
            raise ValueError("quiz requires a scripture or historical source reference")
        if self.layout == "v1" and (not self.scripture_references or self.historical_references):
            raise ValueError("historical source questions require clean layout v2")
        if (
            self.layout == "v2"
            and self.scripture_references
            and not any(reference in self.explanation for reference in self.scripture_references)
        ):
            raise ValueError(
                "layout v2 quiz specs must cite at least one scripture reference in the "
                "post-vote explanation (references are never shown before voting)"
            )
        if self.historical_references:
            if self.layout != "v2" or not self.trainer_cta:
                raise ValueError("historical source questions require clean layout v2 and trainer CTA")
            if "\n\n" not in self.explanation or not any(
                reference in self.explanation.split("\n\n")[-1] for reference in self.historical_references
            ):
                raise ValueError("historical source must be cited in the post-vote source line")
            if self.scripture_references and not any(
                reference in self.explanation.split("\n\n")[-1] for reference in self.scripture_references
            ):
                raise ValueError("mixed-source quiz must cite scripture in the post-vote source line")
        if any(not option.strip() or len(option) > 100 for option in self.options):
            raise ValueError("quiz options must contain 1..100 visible characters")
        if len({option.casefold() for option in self.options}) != len(self.options):
            raise ValueError("quiz options must be unique")
        if self.correct_option_index >= len(self.options):
            raise ValueError("quiz correct_option_index is outside the options list")
        if any(not reference.strip() for reference in self.scripture_references):
            raise ValueError("quiz scripture references must be non-empty")
        if any(not reference.strip() for reference in self.historical_references):
            raise ValueError("quiz historical references must be non-empty")
        if self.trainer_cta:
            if self.layout != "v2":
                raise ValueError("trainer CTA requires clean quiz layout v2")
            render_quiz_trainer_explanation(self.explanation)
        return self


def series_spec_path(series_id: str) -> Path:
    directory = ARCHIVED_QUIZ_DIR if series_id in RETIRED_SERIES_IDS else QUIZ_DIR
    return directory / f"{series_id}.json"


def series_runtime_path(series_id: str) -> Path:
    directory = ARCHIVED_QUIZ_DIR if series_id in RETIRED_SERIES_IDS else QUIZ_DIR
    return directory / f"{series_id}-runtime.json"


def series_v2_spec_path(series_id: str) -> Path:
    return QUIZ_DIR / f"{series_id}-v2.json"


def series_v2_runtime_path(series_id: str) -> Path:
    return QUIZ_DIR / f"{series_id}-v2-runtime.json"


def series_ledger_relative_path(series_id: str) -> str:
    return f"{STATE_LEDGER_PREFIX}/{series_id}-ledger.json"


class LordchristQuizSeriesSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_name: Literal["video-channel-manager.lordchrist-quiz-series-spec"]
    schema_version: Literal[1]
    series_id: str = Field(pattern=r"^lordchrist-quiz-series-\d{2}$")
    title: str = Field(min_length=3, max_length=120)
    # Series can contain a complete, independently reviewed eight-to-ten item batch.
    # Never pad a batch with weak questions merely to satisfy a fixed count.
    items: tuple[LordchristQuizSpec, ...] = Field(min_length=8, max_length=10)

    @model_validator(mode="after")
    def validate_series(self) -> "LordchristQuizSeriesSpec":
        ids = [item.publication_id for item in self.items]
        if len(set(ids)) != len(ids):
            raise ValueError("quiz series publication_id values must be unique")
        if any(item.layout != "v2" for item in self.items):
            raise ValueError("quiz series items must use the clean layout v2")
        series_number = int(self.series_id.rsplit("-", 1)[-1])
        # Series 01-04 keep their frozen 48h rhythm. Future series follow the
        # owner cadence regime (2026-12-22): daily during the Christmas
        # intensive, then one item every 2-3 days — steps of 1-3 days are
        # allowed in any mix, but items stay strictly ordered (max one per day).
        steps = [
            current.scheduled_at - previous.scheduled_at
            for previous, current in zip(self.items, self.items[1:], strict=False)
        ]
        if series_number <= 4:
            # Series 01-04 keep the frozen 48h rhythm. The single exception is
            # a v2 successor spec (Series 03 HOLD lift, owner directive
            # 2026-12-26) whose terminal published prefix stays sealed in the
            # past while untouched pending slots are re-dated to the future:
            # exactly one step may exceed two days (the successor gap); every
            # other step stays exactly two days and strictly ordered.
            two_days = timedelta(days=2)
            exceptional = [step for step in steps if step != two_days]
            if len(exceptional) > 1 or (exceptional and exceptional[0] <= two_days):
                raise ValueError("quiz series items must be scheduled exactly two days apart")
        elif any(step not in (timedelta(days=1), timedelta(days=2), timedelta(days=3)) for step in steps):
            raise ValueError("future quiz series items must be scheduled one to three days apart")
        return self


def load_quiz_series(path: Path) -> LordchristQuizSeriesSpec:
    try:
        return LordchristQuizSeriesSpec.model_validate(parse_evidence(path.read_text(encoding="utf-8")))
    except (OSError, ValueError) as exc:
        raise ValueError(f"invalid lordchrist quiz series spec {path}: {exc}") from exc


def build_series_candidate(
    profile: TelegramChannelProfile,
    series: LordchristQuizSeriesSpec,
    binding: TelegramTargetBinding,
    *,
    release_version: int = 1,
) -> GenericReleaseQueue:
    if release_version not in {1, 2}:
        raise ValueError("quiz series release_version must be 1 or 2")
    if binding.project_key != profile.project_key or binding.profile_sha256 != profile.digest:
        raise ValueError("quiz target binding differs from the selected channel profile")
    if binding.channel_username.casefold() != profile.channel_username.casefold():
        raise ValueError("quiz target binding channel differs from the selected channel profile")
    items = []
    for sequence, spec in enumerate(series.items, start=1):
        payload = _render_spec_poll(
            profile,
            spec,
            include_trainer_cta=_requires_default_trainer_cta(profile, spec.publication_id),
        )
        items.append(
            GenericReleaseItem(
                sequence=sequence,
                publication_id=spec.publication_id,
                scheduled_at=spec.scheduled_at,
                source_sha256=spec_source_sha256(spec),
                payload=payload,
            )
        )
    return GenericReleaseQueue(
        schema_name="video-channel-manager.telegram-release-queue",
        schema_version=1,
        release_id=f"{series.series_id}-v{release_version}",
        project_key=profile.project_key,
        channel_username=profile.channel_username,
        profile_sha256=profile.digest,
        timezone=profile.timezone,
        daily_verified_limit=profile.daily_verified_limit,
        target_binding_sha256=binding.digest,
        chat_id=binding.chat_id,
        bot_id=binding.bot_id,
        bot_username=binding.bot_username,
        release_authorized=False,
        items=tuple(items),
    )


OWNER_PUBLISH_FIRST_POLICY_URL = (
    "https://github.com/FedorMilovanov/video-channel-manager/pull/1148#issuecomment-7287596085"
)
OWNER_PUBLISH_FIRST_COMMENT_ID = 7287596085
OWNER_PUBLISH_FIRST_PR_NUMBER = 1148
OWNER_PUBLISH_FIRST_MERGED_COMMIT_SHA = "d3b68e70d84e75a348c0bf7bd7d2f514c0cdbac7"
# PR #1148 is the owner's publish-first decision for 18 quote-v6 candidates.
# PR #1164 explicitly references it while separately authorizing this exact
# Series 04 quiz release; only the #1164 merge grants quiz-series authority.
OWNER_SERIES04_DECISION_URL = "https://github.com/FedorMilovanov/video-channel-manager/pull/1164"
OWNER_SERIES04_DECISION_PR_NUMBER = 1164
OWNER_SERIES04_DECISION_MERGED_COMMIT_SHA = "80901e1912290d6f87d2094ce9712def0e1ca6c9"
OWNER_SERIES04_AUTHORIZATION = (
    "Owner-authorized publish-first rollout of lordchrist-quiz-series-04 on 2026-11-30 "
    "with 4 distractor refinements, 2-2-2-2 answer balance, and 48h schedule starting "
    "2026-12-01 13:00 MSK; human review follows verified Telegram publication."
)
# Pin the exact publication IDs and source hashes contained in the #1164 merge.
# Comparing against this list prevents a mutable spec and local signoff from
# being changed together while reusing the old owner authorization.
OWNER_SERIES04_APPROVED_ITEMS = (
    (
        "lordchrist-quiz-s04-melchizedek-greater",
        "sha256:6ac7d8c4b9c54749883ba1435c65d93bf109e15e34925e0fc1b23a761663425b",
    ),
    ("lordchrist-quiz-s04-ark-right-order", "sha256:70878f3236f095686f18feae3a0dc1e0c091f20eb098202659c1cb84e1110dcc"),
    ("lordchrist-quiz-s04-bronze-serpent", "sha256:c87885babfc7bb59aae0212a506ae7977797f9e0029b8cff720ad41b2d087fc9"),
    ("lordchrist-quiz-s04-isaac-return", "sha256:7aef382bf607ef9b6682f09f655ca696cba6a2ab61fe33bf2dacd16a74999990"),
    ("lordchrist-quiz-s04-david-bread", "sha256:9144bee340f0dd4cd796ab68edf68ea4113a1aea7e6748122d647ed53c161ff8"),
    ("lordchrist-quiz-s04-one-sacrifice", "sha256:3af57b453aa1163fafec1dede22ea87cd8800336434cd961fcd00dc9b389e5df"),
    ("lordchrist-quiz-s04-faith-and-works", "sha256:6798007dd6e0294cafb085278bd2969d7a06f1b63efb6ad00cb0ce6e395dcea6"),
    ("lordchrist-quiz-s04-adam-christ", "sha256:9c07f4f7084f6ffcf86598153885d1df1f2fba7b773535b807fc0450aeb902ec"),
)

OWNER_SERIES05_POLICY_URL = (
    "https://github.com/FedorMilovanov/video-channel-manager/issues/1009#issuecomment-7907733184"
)
OWNER_SERIES05_POLICY_COMMENT_ID = 7907733184
OWNER_SERIES05_DECISION_URL = "https://github.com/FedorMilovanov/video-channel-manager/pull/1342"
OWNER_SERIES05_DECISION_PR_NUMBER = 1342
OWNER_SERIES05_DECISION_MERGED_COMMIT_SHA = "72337150b2e2f0b35242420104bfc0acd4e54df8"
OWNER_SERIES05_AUTHORIZATION = (
    "Owner-authorized publish-first rollout of lordchrist-quiz-series-05 on 2026-12-21 "
    "without independent PR APPROVED requirement; 10 Christmas items (48h schedule starting "
    "2026-12-22 15:00 MSK, layout v2, trainer CTA), human review follows verified Telegram publication."
)
OWNER_SERIES05_APPROVED_ITEMS = (
    (
        "lordchrist-quiz-s05-matthew1-missing-kings",
        "sha256:6940feecb6f8c887befd030da883c9b2e69c2c3e2e8ee61c01591f9bae528477",
    ),
    (
        "lordchrist-quiz-s05-origen-chrysostom-star",
        "sha256:712cc1b9b1253efcc133fee5e4479523c947c2a10dbd39597c75ec5baf587dca",
    ),
    (
        "lordchrist-quiz-s05-hosea11-exodus-typology",
        "sha256:57d08d69ae92184f15220fac79aff2bb819ff29140a9268681cd3fe165b741db",
    ),
    (
        "lordchrist-quiz-s05-magnificat-hannah-vow",
        "sha256:d558096767f16d726da216664ca5f6aaec502a68f79b601b2929b9b54cde5c5d",
    ),
    (
        "lordchrist-quiz-s05-julian-2100-to-2101",
        "sha256:d6e7fb6f7af15e6bb77d12c7442c260c72b8216172ded52353e6e509c70be40f",
    ),
    (
        "lordchrist-quiz-s05-luke2-eudokia-letter",
        "sha256:ac3956384c8f92f86291754429c1650e0fa32e1c4345c7663accb919616beb86",
    ),
    (
        "lordchrist-quiz-s05-reformation-holidays",
        "sha256:16a7344ee2ff399265cdc1c888c13013251349d92e899aaa2beed6d82d8392f1",
    ),
    (
        "lordchrist-quiz-s05-leviticus12-two-birds-insight",
        "sha256:c96b6f903fb1a45141f8967017dba37a746304f9f9a05fdf7a18edc42f87f063",
    ),
    (
        "lordchrist-quiz-s05-ambrose-gigas-psalm18",
        "sha256:5b293d0c6c1b54294ecdf4c58dbbfe1dff2ab2486d1970f053a7e3e876b4dfd3",
    ),
    (
        "lordchrist-quiz-s05-galatians4-romans8-abba",
        "sha256:6da985624a99e787f95ecf11876e1cbeb93be3f55c3f9e4478816ccfe5f2ec3e",
    ),
)

# The owner's 2026-12-22 scheduling-regime directive (Christmas intensive:
# one QUIZ daily through 2027-01-07, then every 2-3 days) re-dates only the
# untouched pending Series 05 slots and applies the separately reviewed
# card-5 V2 wording from SERIES_05_CARD5_V2_PROPOSAL_20261221.json. Published
# slot 1 (2026-12-22) keeps its exact v1 item hash; these v2 hashes bind the
# v2 successor signoff and nothing else. The v1 pins above stay byte-frozen
# for the sealed v1 release.
OWNER_SERIES05_V2_AUTHORIZATION = (
    "Owner-authorized publish-first rollout of lordchrist-quiz-series-05-v2 on 2026-12-22 under the owner "
    "scheduling regime (Christmas intensive, one quiz daily through 2027-01-07): 10 Christmas items with the "
    "untouched pending slots re-dated daily 2026-12-23..2026-12-31 at 15:00 MSK (published slot 1 of "
    "2026-12-22 stays immutable), card 5 replaced by the reviewed V2 wording from "
    "SERIES_05_CARD5_V2_PROPOSAL_20261221.json, layout v2, trainer CTA; human review follows verified "
    "Telegram publication."
)
OWNER_SERIES05_V2_APPROVED_ITEMS = (
    (
        "lordchrist-quiz-s05-matthew1-missing-kings",
        "sha256:6940feecb6f8c887befd030da883c9b2e69c2c3e2e8ee61c01591f9bae528477",
    ),
    (
        "lordchrist-quiz-s05-origen-chrysostom-star",
        "sha256:aae73d9a196e3fe4c5627297242d823e8d571f12d881b0f233f3dd6200420288",
    ),
    (
        "lordchrist-quiz-s05-hosea11-exodus-typology",
        "sha256:fcbb4807426483a4d00bfdd4d83fb4b61048905c3026ae5a10e3211606a7777d",
    ),
    (
        "lordchrist-quiz-s05-magnificat-hannah-vow",
        "sha256:da76aa7fbc89d692cb3999c60488eebe8888631ce4f3d798e7d802e718806e36",
    ),
    (
        "lordchrist-quiz-s05-julian-2100-to-2101",
        "sha256:621ad285ee134dcd46a59189fe032d89e9a6effbff080c8ff394f3a1d6cefef7",
    ),
    (
        "lordchrist-quiz-s05-luke2-eudokia-letter",
        "sha256:7c23c5553d9073df8b4bf65d26f6b33b83dc97c4f4704283ade4cb364e3b8dfc",
    ),
    (
        "lordchrist-quiz-s05-reformation-holidays",
        "sha256:1c02a660faeba812ef21533f1dfdce0c75b8271102f23b91240febff06f0d766",
    ),
    (
        "lordchrist-quiz-s05-leviticus12-two-birds-insight",
        "sha256:6e13a53e47226628d591f8db4792c4a2bbfbfa2ae371a498f76740dc4d4ace46",
    ),
    (
        "lordchrist-quiz-s05-ambrose-gigas-psalm18",
        "sha256:2af43ad336a011235baed97354f46fc2c01d03cd7a1860b3a2d71346bec72fe8",
    ),
    (
        "lordchrist-quiz-s05-galatians4-romans8-abba",
        "sha256:99971ab8d99b20935aca70ae4de69e4130b2244844df9587e2f3084fb288048d",
    ),
)


# Series 06/07 publish-first extension (owner selection 2026-12-26 in the
# Arena session; policy basis is the same owner comment 7907733184 that
# authorizes verified new series without repeated formal approvals). The
# series decision pin is PR #1419, which merged the substantively
# re-verified specs (including the S06#4 ambiguity fix); the exact item
# hashes below bind the signoffs to those merged bytes and nothing else.
OWNER_SERIES67_DECISION_URL = "https://github.com/FedorMilovanov/video-channel-manager/pull/1419"
OWNER_SERIES67_DECISION_PR_NUMBER = 1419
OWNER_SERIES67_DECISION_MERGED_COMMIT_SHA = "65e6b1c440bd4352b55d814ba41b5432c96dd8ad"
OWNER_SERIES06_AUTHORIZATION = (
    "Owner-authorized publish-first rollout of lordchrist-quiz-series-06 on 2026-12-26 "
    "under owner policy issuecomment 7907733184 and decision PR #1419: 10 items "
    "2027-01-01..2027-01-13 15:00 MSK after substantive re-verification (S06#4 ambiguity "
    "fixed in PR #1419); human review follows verified Telegram publication."
)
OWNER_SERIES07_AUTHORIZATION = (
    "Owner-authorized publish-first rollout of lordchrist-quiz-series-07 on 2026-12-26 "
    "under owner policy issuecomment 7907733184 and decision PR #1419: 10 items "
    "2027-01-15..2027-02-02 15:00 MSK after substantive re-verification; "
    "human review follows verified Telegram publication."
)
OWNER_SERIES06_APPROVED_ITEMS = (
    (
        "lordchrist-quiz-s06-chronography-354",
        "sha256:5f13a96b264f3b7a5cbe1e7c33ce31e285a714837c80d5cd8249b4366b329592",
    ),
    (
        "lordchrist-quiz-s06-micah-david-shepherd",
        "sha256:2957adc9eab30fad350dfa0d1ff1150ed64126f98f7675bb5b83f25ba9c122ff",
    ),
    (
        "lordchrist-quiz-s06-augustine-march25-dec25",
        "sha256:d523a6cc033b2b448a2f644402ac0824ede293b84faa65cc88d4d1ebcfe52a16",
    ),
    (
        "lordchrist-quiz-s06-magi-paidion-brephos",
        "sha256:a82eea4de3bcbafce930fbc44e2128d7b997bfd8dc1d6d8b94f6ba5ea5f4188a",
    ),
    (
        "lordchrist-quiz-s06-katalyma-pandocheion",
        "sha256:5771eeafd7713467df4eec5608e1a82c2a5f530799690e775ff692967201e346",
    ),
    (
        "lordchrist-quiz-s06-dionysius-anno-domini",
        "sha256:bb64230de0eb457641437a4fcea33bbcebcf85f9921099e264457341b7250d19",
    ),
    (
        "lordchrist-quiz-s06-anna-84-years",
        "sha256:1fe678d9901c379b79aab53192012c800c8f62cf9ef70ac44e8496506a0d3893",
    ),
    (
        "lordchrist-quiz-s06-luke-acts-censuses",
        "sha256:91445e1e9d1205cddfd8ee4c103424d9bf80015ca92996abe71476d63cb882d0",
    ),
    (
        "lordchrist-quiz-s06-december-25-theories",
        "sha256:0e2125d0e35022ac128a2a444787e59b54d2d5bfc4d64864c5f7f5b1aad71d12",
    ),
    (
        "lordchrist-quiz-s06-matthew2-prophets-plural",
        "sha256:4fdfd5e63a4e9860e1473d1a5bbcd9bb96ed94a67de4ad10d4cd6a1a02169bd5",
    ),
)
OWNER_SERIES07_APPROVED_ITEMS = (
    (
        "lordchrist-quiz-s07-rachel-weeping-hope",
        "sha256:ceba5cefb6a228498ad8881202c99d56ce8704d9c7eb05b236c1f67ef3c7f757",
    ),
    (
        "lordchrist-quiz-s07-cassian-egypt-epiphany",
        "sha256:580011cc0fe5596f5d6c4374eb845367ce411c6bbc2abc6407e5ce8cf17685ea",
    ),
    (
        "lordchrist-quiz-s07-isaiah9-father-eternity",
        "sha256:70101477f5167c94dab48fa05bf985ccdef2957f637fd49d012130aa0fd5b30c",
    ),
    (
        "lordchrist-quiz-s07-hebrews2-seed-abraham",
        "sha256:e8665697913bbe970afde974538725aa4e83584770302d60226f182dd03a68fb",
    ),
    (
        "lordchrist-quiz-s07-jesus-and-emmanuel-names",
        "sha256:48b9a9916e1b7ee929ca84733b53f25189962b910278f89c4189dbf91d5f99b3",
    ),
    (
        "lordchrist-quiz-s07-chrysostom-antioch-386",
        "sha256:68cf6d0273548c0bc048f65953da3cf5b30c1f480c9ab64a8be8f429f303ca66",
    ),
    (
        "lordchrist-quiz-s07-simeon-servant-light",
        "sha256:adcd4030d6ef569d7fc5c056e41838ec2377640b58b511fcd9264affb4edd99e",
    ),
    (
        "lordchrist-quiz-s07-galatians4-woman-and-law",
        "sha256:0af475dd3e5690be448be5e159f2554244923b21071bf06ad5f27ad98e4014fc",
    ),
    (
        "lordchrist-quiz-s07-philippians2-kenosis-grammar",
        "sha256:eaf24e0ee8553ca61d98063e936cb45afbf52fea66845d8d79e8a34dac64c197",
    ),
    (
        "lordchrist-quiz-s07-titus2-two-epiphanies",
        "sha256:a2c9829bef1b4270202740b3bbe41286b9263d877359e923bce7634cf877a337",
    ),
)


def require_future_series_editorial_signoff(
    series: LordchristQuizSeriesSpec,
    *,
    release_version: int = 1,
) -> None:
    """Fail closed for new quiz releases until each exact item has verified signoff.

    Historical Series 01/02 are retired; Series 03 has an unconditional
    execution HOLD. Their old sealed receipts must not be retroactively altered.
    A signoff file is a necessary record, not cryptographic proof that an
    external person actually read the text. PR #1148 comment 7287596085 was
    specific to 18 quote-v6 candidates. PR #1164 explicitly references that
    owner decision while separately authorizing only Series 04 as a quiz
    release; the exact #1164 merge is the quiz-series authority and is not reusable.
    """
    if release_version not in {1, 2}:
        raise ValueError("future quiz release_version must be 1 or 2")
    if series.series_id in {
        "lordchrist-quiz-series-01",
        "lordchrist-quiz-series-02",
        "lordchrist-quiz-series-03",
    }:
        return
    path = (
        QUIZ_DIR / f"{series.series_id}-v2-editorial-signoff.json"
        if release_version == 2
        else QUIZ_DIR / f"{series.series_id}-editorial-signoff.json"
    )
    try:
        signoff = parse_evidence(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError("future quiz release requires per-item independent editorial signoff") from exc
    if not isinstance(signoff, dict):
        raise ValueError("future quiz editorial signoff must be a JSON object")
    reviews = signoff.get("items")
    approval_state = signoff.get("approval_state")
    if (
        signoff.get("series_id") != series.series_id
        or approval_state
        not in {
            "independent_human_approved",
            "owner_publish_first_post_publication_human_review",
        }
        or not isinstance(reviews, list)
        or len(reviews) != len(series.items)
    ):
        raise ValueError("future quiz editorial signoff has wrong series, state or item count")
    requirements = (
        "scripture_context_checked",
        "russian_reader_checked",
        "single_correct_answer_checked",
        "three_distractors_checked",
        "post_vote_explanation_checked",
    )
    if approval_state == "owner_publish_first_post_publication_human_review":
        # Owner publish-first stays bound to Series 04/05 v1, to the
        # separately digest-pinned Series 05 v2 successor that carries the
        # owner's 2026-12-22 scheduling regime, and to Series 06/07 v1
        # pinned to decision PR #1419 (owner selection 2026-12-26); no
        # other series or version may reuse it.
        owner_branch_allowed = (
            release_version == 1
            and series.series_id
            in {
                "lordchrist-quiz-series-04",
                "lordchrist-quiz-series-05",
                "lordchrist-quiz-series-06",
                "lordchrist-quiz-series-07",
            }
        ) or (release_version == 2 and series.series_id == "lordchrist-quiz-series-05")
        if not owner_branch_allowed:
            raise ValueError(
                "owner publish-first authorization is restricted to owner-authorized Series 04, 05 (including "
                "the pinned Series 05 v2 successor), 06 and 07; other future series require independent human review"
            )
        if series.series_id == "lordchrist-quiz-series-04":
            if (
                signoff.get("owner_policy_decision_url") != OWNER_PUBLISH_FIRST_POLICY_URL
                or signoff.get("owner_policy_comment_id") != OWNER_PUBLISH_FIRST_COMMENT_ID
                or signoff.get("owner_policy_pr_number") != OWNER_PUBLISH_FIRST_PR_NUMBER
                or signoff.get("owner_policy_merged_commit_sha") != OWNER_PUBLISH_FIRST_MERGED_COMMIT_SHA
                or signoff.get("owner_series_decision_url") != OWNER_SERIES04_DECISION_URL
                or signoff.get("owner_series_decision_pr_number") != OWNER_SERIES04_DECISION_PR_NUMBER
                or signoff.get("owner_series_decision_merged_commit_sha") != OWNER_SERIES04_DECISION_MERGED_COMMIT_SHA
                or signoff.get("owner_series_authorization") != OWNER_SERIES04_AUTHORIZATION
                or signoff.get("independent_human_pre_publication_review_claimed") is not False
            ):
                raise ValueError(
                    "owner publish-first quiz signoff is missing exact policy and series authorization provenance"
                )
            expected_items: tuple[tuple[str, str], ...] = OWNER_SERIES04_APPROVED_ITEMS
            decision_ref = "PR #1164"
        elif series.series_id in {"lordchrist-quiz-series-06", "lordchrist-quiz-series-07"}:
            expected_authorization = (
                OWNER_SERIES06_AUTHORIZATION
                if series.series_id == "lordchrist-quiz-series-06"
                else OWNER_SERIES07_AUTHORIZATION
            )
            if (
                signoff.get("owner_policy_decision_url") != OWNER_SERIES05_POLICY_URL
                or signoff.get("owner_policy_comment_id") != OWNER_SERIES05_POLICY_COMMENT_ID
                or signoff.get("owner_series_decision_url") != OWNER_SERIES67_DECISION_URL
                or signoff.get("owner_series_decision_pr_number") != OWNER_SERIES67_DECISION_PR_NUMBER
                or signoff.get("owner_series_decision_merged_commit_sha") != OWNER_SERIES67_DECISION_MERGED_COMMIT_SHA
                or signoff.get("owner_series_authorization") != expected_authorization
                or signoff.get("independent_human_pre_publication_review_claimed") is not False
            ):
                raise ValueError(
                    "owner publish-first quiz signoff is missing exact policy and series authorization provenance"
                )
            expected_items = (
                OWNER_SERIES06_APPROVED_ITEMS
                if series.series_id == "lordchrist-quiz-series-06"
                else OWNER_SERIES07_APPROVED_ITEMS
            )
            decision_ref = "PR #1419"
        else:
            expected_authorization = (
                OWNER_SERIES05_V2_AUTHORIZATION if release_version == 2 else OWNER_SERIES05_AUTHORIZATION
            )
            if (
                signoff.get("owner_policy_decision_url") != OWNER_SERIES05_POLICY_URL
                or signoff.get("owner_policy_comment_id") != OWNER_SERIES05_POLICY_COMMENT_ID
                or signoff.get("owner_series_decision_url") != OWNER_SERIES05_DECISION_URL
                or signoff.get("owner_series_decision_pr_number") != OWNER_SERIES05_DECISION_PR_NUMBER
                or signoff.get("owner_series_decision_merged_commit_sha") != OWNER_SERIES05_DECISION_MERGED_COMMIT_SHA
                or signoff.get("owner_series_authorization") != expected_authorization
                or signoff.get("independent_human_pre_publication_review_claimed") is not False
            ):
                raise ValueError(
                    "owner publish-first quiz signoff is missing exact policy and series authorization provenance"
                )
            expected_items = OWNER_SERIES05_V2_APPROVED_ITEMS if release_version == 2 else OWNER_SERIES05_APPROVED_ITEMS
            decision_ref = "PR #1342 (Series 05 v1) / the pinned Series 05 v2 successor"
        for spec, review in zip(series.items, reviews, strict=True):
            if not isinstance(review, dict):
                raise ValueError("future quiz editorial item review must be an object")
            preparer = review.get("prepared_by")
            authorizer = review.get("authorized_by")
            distractor_notes = review.get("distractor_rejections")
            owner_item_requirements: tuple[str, ...] = requirements if spec.scripture_references else requirements[1:]
            if spec.historical_references:
                owner_item_requirements += ("source_context_checked",)
            if (
                review.get("publication_id") != spec.publication_id
                or review.get("source_sha256") != spec_source_sha256(spec)
                or review.get("status") != "approved_for_publish_first"
                or review.get("reviewer_type") != "owner_publish_first_delegated_audit"
                or not isinstance(preparer, str)
                or not preparer.strip()
                or authorizer != "FedorMilovanov"
                or preparer.strip().casefold() == authorizer.casefold()
                or not isinstance(distractor_notes, list)
                or len(distractor_notes) != 3
                or any(not isinstance(note, str) or len(note.strip()) < 20 for note in distractor_notes)
                or any(review.get(field) is not True for field in owner_item_requirements)
            ):
                raise ValueError(
                    "future quiz editorial approval missing exact owner publish-first evidence "
                    f"for {spec.publication_id}"
                )
        authorized_items = tuple((review["publication_id"], review["source_sha256"]) for review in reviews)
        if authorized_items != expected_items:
            series_label = {
                "lordchrist-quiz-series-04": "Series 04",
                "lordchrist-quiz-series-05": "Series 05",
                "lordchrist-quiz-series-06": "Series 06",
                "lordchrist-quiz-series-07": "Series 07",
            }[series.series_id]
            raise ValueError(
                f"owner publish-first signoff differs from the exact {series_label} item set authorized by {decision_ref}"
            )
        return

    for spec, review in zip(series.items, reviews, strict=True):
        if not isinstance(review, dict):
            raise ValueError("future quiz editorial item review must be an object")
        reviewer = review.get("reviewed_by")
        preparer = review.get("prepared_by")
        review_url = review.get("review_url")
        item_requirements: tuple[str, ...] = requirements if spec.scripture_references else requirements[1:]
        if spec.historical_references:
            item_requirements += ("source_context_checked",)
        if (
            review.get("publication_id") != spec.publication_id
            or review.get("source_sha256") != spec_source_sha256(spec)
            or review.get("status") != "approved"
            or review.get("reviewer_type") != "human"
            or not isinstance(reviewer, str)
            or not reviewer.strip()
            or not isinstance(preparer, str)
            or not preparer.strip()
            or reviewer.strip().casefold() == preparer.strip().casefold()
            or not isinstance(review_url, str)
            or not review_url.startswith("https://github.com/FedorMilovanov/video-channel-manager/pull/")
            or "#pullrequestreview-" not in review_url
            or any(review.get(field) is not True for field in item_requirements)
        ):
            raise ValueError(
                f"future quiz editorial approval missing exact independent evidence for {spec.publication_id}"
            )
    # Local claims are insufficient: verify the actual GitHub review and the
    # complete series source at the final reviewed PR head before authorizing.
    try:
        path = series_v2_spec_path(series.series_id) if release_version == 2 else series_spec_path(series.series_id)
        if path.is_symlink():
            raise ValueError("quiz reviewed source may not be a symlink")
        source = path.read_bytes()
        if load_quiz_series(path) != series:
            raise ValueError("quiz source changed during review verification")
        kwargs: dict[str, Any] = {}
        if release_version == 2:
            kwargs["series_path"] = f"content/telegram/lordchrist/quiz/{series.series_id}-v2.json"
        verify_quiz_review_provenance(
            series_id=series.series_id,
            series_bytes=source,
            item_reviews=reviews,
            token=os.environ.get("GITHUB_TOKEN", ""),
            **kwargs,
        )
        if path.is_symlink() or path.read_bytes() != source:
            raise ValueError("quiz source changed during review verification")
    except (OSError, ValueError) as exc:
        raise ValueError(
            "future quiz review provenance is not independently verified; release remains on HOLD"
        ) from exc


def build_series_runtime(
    profile: TelegramChannelProfile,
    series: LordchristQuizSeriesSpec,
    binding: TelegramTargetBinding,
    *,
    reviewed_by: str,
    reviewed_at: datetime,
    release_version: int = 1,
) -> GenericReleaseQueue:
    candidate = build_series_candidate(profile, series, binding, release_version=release_version)
    require_not_historical_quiz(candidate)
    require_future_series_editorial_signoff(series, release_version=release_version)
    return authorize_release_candidate(
        candidate,
        profile=profile,
        binding=binding,
        expected_candidate_sha256=candidate.candidate_digest(),
        reviewed_by=reviewed_by,
        reviewed_at=reviewed_at,
    )


def _load_series_bundle(
    series_id: str,
    *,
    release_version: int = 1,
) -> tuple[LordchristQuizSeriesSpec, GenericReleaseQueue]:
    if release_version not in {1, 2}:
        raise ValueError("quiz release_version must be 1 or 2")
    spec = series_v2_spec_path(series_id) if release_version == 2 else series_spec_path(series_id)
    runtime = series_v2_runtime_path(series_id) if release_version == 2 else series_runtime_path(series_id)
    series = load_quiz_series(spec)
    if series.series_id != series_id:
        raise ValueError("quiz series_id differs from the requested series")
    return series, load_quiz_release(runtime)


def validate_series(
    series_id: str,
    *,
    require_release_authorized: bool = False,
    require_execution_authorized: bool = False,
    release_version: int = 1,
    quiz_execution: QuizRolloutExecution | None = None,
) -> dict[str, object]:
    profile = load_channel_profile(PROFILE_PATH)
    binding = load_target_binding(BINDING_PATH, profile)
    if release_version == 1:
        series, release = _load_series_bundle(series_id)
        candidate = build_series_candidate(profile, series, binding)
    else:
        series, release = _load_series_bundle(series_id, release_version=release_version)
        candidate = build_series_candidate(profile, series, binding, release_version=release_version)
    if release.release_id != f"{series_id}-v{release_version}":
        raise ValueError("quiz series runtime release_id differs from requested release version")
    if len(release.items) != len(candidate.items):
        raise ValueError("quiz series runtime item count differs from the reviewed series spec")
    for actual, expected in zip(release.items, candidate.items, strict=True):
        if actual.publication_id != expected.publication_id or actual.source_sha256 != expected.source_sha256:
            raise ValueError("quiz series runtime item differs from the reviewed series spec")
        if actual.payload.model_dump(mode="json") != expected.payload.model_dump(mode="json"):
            raise ValueError("quiz series runtime payload differs from the payload rebuilt from the spec")
    if release.profile_sha256 != profile.digest or release.target_binding_sha256 != binding.digest:
        raise ValueError("quiz series runtime release is not bound to the exact profile and target binding")
    if (release.chat_id, release.bot_id, release.bot_username) != (
        binding.chat_id,
        binding.bot_id,
        binding.bot_username,
    ):
        raise ValueError("quiz series runtime release target fields differ from the target binding")
    if require_release_authorized or require_execution_authorized:
        require_future_series_editorial_signoff(series, release_version=release_version)
        if not release.release_authorized or release.reviewed_candidate_sha256 != candidate.candidate_digest():
            raise ValueError("quiz series runtime release is not authorized for the exact reviewed candidate")
    if require_execution_authorized and series_id in EDITORIAL_HOLD_SERIES_IDS:
        raise ValueError("quiz series is on editorial hold after owner rejection; execution forbidden")
    if require_execution_authorized and series_id in RETIRED_SERIES_IDS:
        raise ValueError("retired quiz series is historical evidence only; execution forbidden")
    if require_execution_authorized:
        if quiz_execution is None:
            require_execution_not_held(release)
        else:
            require_execution_not_held(release, quiz_execution=quiz_execution)
    if require_execution_authorized and not profile.provider_writes_authorized:
        raise ValueError("quiz channel profile is write-disabled")
    return {
        "series_id": series_id,
        "release_id": release.release_id,
        "release_authorized": release.release_authorized,
        "items": len(release.items),
        "first_scheduled_at": release.items[0].scheduled_at.isoformat(),
        "last_scheduled_at": release.items[-1].scheduled_at.isoformat(),
        "profile_sha256": release.profile_sha256,
    }


def _parse_quiz_ledger(snapshot: bytes) -> GenericPublicationLedger:
    # An exact digest binds bytes; it cannot disambiguate two states for a slot.
    data = parse_evidence(snapshot.decode("utf-8"))
    if not isinstance(data, dict) or type(data.get("schema_version")) is not int:
        raise ValueError("quiz ledger requires an integer schema version")
    return GenericPublicationLedger.model_validate(data)


QUIZ_DIGEST = "sha256:e60afbf28e470f22090ac3f065cd0e98b99a5d6d56339b52ccdc66081e1bc0df"
QUIZ_V2_DIGEST = SERIES04_SUCCESSOR_CANDIDATE_DIGEST
QUIZ_LAG_MINUTES = 360


def _series_recovery_projection(
    release: GenericReleaseQueue, ledger: GenericPublicationLedger, now: datetime
) -> dict[str, Any]:
    from video_channel_manager.telegram_publication_freshness import publication_deadline

    verify_ledger_against_release(ledger, release)
    if any(e.published_at_utc and e.published_at_utc > now for e in ledger.entries.values()):
        raise ValueError("future receipt")
    zone = ZoneInfo(release.timezone)
    items = []
    for item in release.items:
        pid = item.publication_id
        entry = ledger.entries[pid]
        if entry.state == "published":
            continue
        deadline = publication_deadline(release, pid, max_lag_minutes=QUIZ_LAG_MINUTES)
        clean = GenericLedgerEntry(publication_id=pid, provider_payload_sha256=entry.provider_payload_sha256)
        # Do not infer absence from optional defaults or a free-form last_error alone.
        complete = clean.model_dump().keys() <= entry.model_fields_set
        reason: str = entry.state
        action = "reconcile_first"
        if complete and entry == clean:
            if now < deadline:
                continue
            reason = "expired_pending"
            action = "review_missed_slot"
        elif entry.state == "skipped" and complete and now >= deadline:
            expected = clean.model_copy(
                update={
                    "state": "skipped",
                    "last_error": f"publication freshness deadline expired at {deadline.isoformat()} before dispatch",
                }
            )
            if entry == expected:
                reason = "expired_before_dispatch"
                action = "review_missed_slot"
        items.append(
            {
                "publication_id": pid,
                "source_sha256": item.source_sha256,
                "scheduled_at": item.scheduled_at.astimezone(zone).isoformat(),
                "provider_payload_sha256": entry.provider_payload_sha256,
                "deadline": deadline.astimezone(zone).isoformat(),
                "overdue_seconds": max(0, int((now - deadline).total_seconds())),
                "reason": reason,
                "provider_effect": entry.provider_effect,
                "next_action": action,
            }
        )
    return {"release_id": ledger.release_id, "release_digest": ledger.release_digest, "items": items}


def series04_recovery(release: GenericReleaseQueue, ledger: GenericPublicationLedger, now: datetime) -> dict[str, Any]:
    """Project the whole bound series, independently of today's slot. Never authorize a retry."""
    if now.utcoffset() is None or release.digest not in {QUIZ_DIGEST, QUIZ_V2_DIGEST}:
        raise ValueError("unreviewed calendar or missing observer timezone")
    return _series_recovery_projection(release, ledger, now)


def future_series_recovery(
    release: GenericReleaseQueue, ledger: GenericPublicationLedger, now: datetime
) -> dict[str, Any]:
    """Project an active future QUIZ release (Series 05–99 v1/v2). Never authorize a retry."""
    if (
        now.utcoffset() is None
        or re.fullmatch(r"lordchrist-quiz-series-(?:0[5-9]|[1-9][0-9])-v[12]", release.release_id) is None
        or not release.release_authorized
    ):
        raise ValueError("unreviewed future quiz release or missing observer timezone")
    return _series_recovery_projection(release, ledger, now)


def preview_series04_trainer_successor(
    ledger_snapshot: bytes, *, expected_ledger_sha256: str, as_of: datetime
) -> tuple[GenericReleaseQueue, GenericPublicationLedger]:
    """Project a non-executable v2 and ledger from the exact v1 snapshot.

    Read-only: never authorize, persist state, select a runtime, or dispatch.
    A future cutover must recheck the protected branch under its writer lock.
    """
    series_id = "lordchrist-quiz-series-04"
    snapshot_digest = "sha256:" + hashlib.sha256(ledger_snapshot).hexdigest()
    if snapshot_digest != expected_ledger_sha256:
        raise ValueError("quiz successor ledger snapshot changed; rebuild the preview")
    if as_of.tzinfo is None or as_of.utcoffset() is None:
        raise ValueError("quiz successor preview timestamp must be timezone-aware")

    validate_series(series_id, require_execution_authorized=True)
    series, old = _load_series_bundle(series_id)
    if old.digest != QUIZ_DIGEST:
        raise ValueError("quiz successor requires the exact original Series 04 v1")
    ledger = _parse_quiz_ledger(ledger_snapshot)
    verify_ledger_against_release(ledger, old)
    profile = load_channel_profile(PROFILE_PATH)
    binding = load_target_binding(BINDING_PATH, profile)

    pending: set[str] = set()
    message_ids: set[int] = set()
    specs = []
    for spec, item in zip(series.items, old.items, strict=True):
        entry = ledger.entries[item.publication_id]
        untouched = GenericLedgerEntry(
            publication_id=item.publication_id,
            provider_payload_sha256=item.payload.provider_payload_sha256,
        )
        if entry.state == "pending":
            if entry != untouched:
                raise ValueError(f"quiz successor pending slot is not pristine: {item.publication_id}")
            if item.scheduled_at <= as_of:
                raise ValueError(f"quiz successor pending slot is already due: {item.publication_id}")
            pending.add(item.publication_id)
            specs.append(LordchristQuizSpec.model_validate({**spec.model_dump(), "trainer_cta": True}))
            continue
        if entry.state not in {"published", "skipped"} or pending:
            raise ValueError(
                f"quiz successor requires a terminal prefix and pristine pending suffix: {item.publication_id}"
            )
        if entry.state == "published":
            if (
                entry.message_id is None
                or entry.message_id in message_ids
                or entry.actual_chat_id != binding.chat_id
                or entry.actual_chat_username != binding.chat_username
                or entry.bot_id != binding.bot_id
                or entry.bot_username != binding.bot_username
                or entry.message_url != f"https://t.me/{binding.chat_username}/{entry.message_id}"
            ):
                raise ValueError(f"quiz successor receipt identity differs: {item.publication_id}")
            message_ids.add(entry.message_id)
        elif entry != untouched.model_copy(update={"state": "skipped", "last_error": entry.last_error}):
            raise ValueError(
                f"quiz successor skipped slot contains unexpected dispatch evidence: {item.publication_id}"
            )
        specs.append(spec)

    if not pending:
        raise ValueError("quiz successor has no untouched future slots")
    edited = LordchristQuizSeriesSpec.model_validate({**series.model_dump(), "items": specs})
    rendered = build_series_candidate(profile, edited, binding)
    candidate = GenericReleaseQueue.model_validate(
        {**rendered.model_dump(mode="json"), "release_id": f"{series_id}-v2"}
    )
    entries = {}
    for previous, current in zip(old.items, candidate.items, strict=True):
        entry = ledger.entries[previous.publication_id]
        if (previous.sequence, previous.publication_id, previous.scheduled_at) != (
            current.sequence,
            current.publication_id,
            current.scheduled_at,
        ):
            raise ValueError("quiz successor changed a publication identity or date")
        if previous.publication_id in pending:
            entries[previous.publication_id] = GenericLedgerEntry(
                publication_id=current.publication_id,
                provider_payload_sha256=current.payload.provider_payload_sha256,
            )
        else:
            if current != previous:
                raise ValueError("quiz successor changed a terminal payload")
            entries[previous.publication_id] = entry.model_copy(deep=True)
    projected = GenericPublicationLedger.model_validate(
        {
            **ledger.model_dump(mode="json"),
            "release_id": candidate.release_id,
            "release_digest": candidate.digest,
            "entries": entries,
        }
    )
    verify_ledger_against_release(projected, candidate)
    return candidate, projected


def series04_trainer_successor_path() -> Path:
    return QUIZ_DIR / "lordchrist-quiz-series-04-v2-runtime.json"


def select_series04_runtime(state_checkout: Path) -> Path:
    """Select the immutable release by the durable ledger, never by file presence."""
    ledger_path = state_checkout / series_ledger_relative_path("lordchrist-quiz-series-04")
    ledger = _parse_quiz_ledger(ledger_path.read_bytes())
    if ledger.release_id == "lordchrist-quiz-series-04-v1":
        path = series_runtime_path("lordchrist-quiz-series-04")
    elif ledger.release_id == "lordchrist-quiz-series-04-v2":
        path = series04_trainer_successor_path()
    else:
        raise ValueError("unexpected Series 04 ledger release identity")
    release = load_quiz_release(path)
    require_execution_not_held(release)
    verify_ledger_against_release(ledger, release)
    return path


def activate_series04_trainer_successor(state_checkout: Path, *, confirm: str) -> GenericPublicationLedger:
    """Apply one separately authorized successor to the isolated writer checkout.

    The caller owns the canonical writer lock and must compare-and-swap the
    exact remote state commit. This command never contacts Telegram or grants
    execution authority.
    """
    match = re.fullmatch(r"ACTIVATE-TRAINER:@lordchrist:(sha256:[0-9a-f]{64}):(sha256:[0-9a-f]{64})", confirm)
    if match is None:
        raise ValueError("exact successor candidate and ledger snapshot confirmation required")
    expected_candidate, expected_snapshot = match.groups()
    path = state_checkout / series_ledger_relative_path("lordchrist-quiz-series-04")
    if path.is_symlink() or not path.is_file():
        raise ValueError("exact existing protected quiz ledger required")
    raw = path.read_bytes()
    candidate, projected = preview_series04_trainer_successor(
        raw, expected_ledger_sha256=expected_snapshot, as_of=datetime.now(UTC)
    )
    if candidate.candidate_digest() != expected_candidate:
        raise ValueError("successor candidate differs from the exact confirmation")
    approved = load_quiz_release(series04_trainer_successor_path())
    if not approved.release_authorized or approved.candidate_digest() != expected_candidate:
        raise ValueError("successor release is not separately authorized for the exact candidate")
    require_execution_not_held(approved)
    migrated = GenericPublicationLedger.model_validate(
        {**projected.model_dump(mode="json"), "release_digest": approved.digest}
    )
    verify_ledger_against_release(migrated, approved)
    if path.read_bytes() != raw:
        raise ValueError("protected quiz ledger changed during cutover preparation")
    save_ledger(path, migrated)
    return migrated


_FUTURE_SERIES_ID_RE = re.compile(r"lordchrist-quiz-series-(0[3-9]|[1-9][0-9])")


def _select_future_series_runtime_path(series_id: str, state_checkout: Path) -> Path:
    """Select a future-series runtime by durable ledger identity, without execution authorization.

    History verification uses this identity-only selection: a superseded release
    (for example Series 03 v1 after its digest-pinned v2 successor) remains
    valid history even though it may no longer execute.
    """
    if _FUTURE_SERIES_ID_RE.fullmatch(series_id) is None:
        raise ValueError("future quiz runtime selection requires Series 03–99")
    ledger_path = state_checkout / series_ledger_relative_path(series_id)
    if ledger_path.is_symlink() or not ledger_path.is_file():
        raise ValueError("exact protected future quiz ledger required")
    ledger = _parse_quiz_ledger(ledger_path.read_bytes())
    if ledger.release_id == f"{series_id}-v1":
        path = series_runtime_path(series_id)
    elif ledger.release_id == f"{series_id}-v2":
        path = series_v2_runtime_path(series_id)
    else:
        raise ValueError("unexpected future quiz ledger release identity")
    verify_ledger_against_release(ledger, load_quiz_release(path))
    return path


def select_future_series_runtime(series_id: str, state_checkout: Path) -> Path:
    """Select a future runtime; sequential content checks stay read-only here."""
    path = _select_future_series_runtime_path(series_id, state_checkout)
    release = load_quiz_release(path)
    if series_id in SEQUENTIAL_ROLLOUT_SERIES_IDS:
        # Selection is also used by read-only admission/history. Execution is
        # authorized only later with the explicit sequential context.
        validate_series(
            series_id,
            require_release_authorized=True,
            release_version=2 if release.release_id == f"{series_id}-v2" else 1,
        )
    else:
        require_execution_not_held(release)
    return path


def preview_future_series_v2_cutover(
    series_id: str,
    ledger_snapshot: bytes,
    *,
    expected_ledger_sha256: str,
    v2_series: LordchristQuizSeriesSpec,
    as_of: datetime,
) -> tuple[GenericReleaseQueue, GenericPublicationLedger]:
    """Project an authorized-content v2 queue and ledger from an exact v1 ledger snapshot.

    Preserves every published/skipped terminal prefix byte-for-byte without replay and
    updates only untouched future pending slots whose scheduled_at is strictly after as_of.
    Read-only: never authorizes execution or persists state.
    """
    if _FUTURE_SERIES_ID_RE.fullmatch(series_id) is None or v2_series.series_id != series_id:
        raise ValueError("future quiz v2 cutover requires matching Series 03–99 identity")
    snapshot_digest = "sha256:" + hashlib.sha256(ledger_snapshot).hexdigest()
    if snapshot_digest != expected_ledger_sha256:
        raise ValueError("future quiz v2 ledger snapshot changed; rebuild the preview")
    if as_of.tzinfo is None or as_of.utcoffset() is None:
        raise ValueError("future quiz v2 preview timestamp must be timezone-aware")

    # Preview is read-only: require reviewed content, not permission to execute.
    # Activation separately preserves its v1 and v2 execution-authorization gates.
    validate_series(series_id, require_release_authorized=True, release_version=1)
    _, old = _load_series_bundle(series_id, release_version=1)
    ledger = _parse_quiz_ledger(ledger_snapshot)
    verify_ledger_against_release(ledger, old)
    if ledger.release_id != f"{series_id}-v1":
        raise ValueError("future quiz v2 cutover requires an active v1 ledger")

    profile = load_channel_profile(PROFILE_PATH)
    binding = load_target_binding(BINDING_PATH, profile)
    rendered = build_series_candidate(profile, v2_series, binding, release_version=2)

    pending: set[str] = set()
    message_ids: set[int] = set()
    for previous, current in zip(old.items, rendered.items, strict=True):
        # Sequence and publication identity are immutable for every slot.
        # Terminal slots additionally keep their exact payload and date;
        # pristine pending slots may be re-dated (owner scheduling regime),
        # but only to a strictly future instant at activation time.
        if (previous.sequence, previous.publication_id) != (current.sequence, current.publication_id):
            raise ValueError(f"future quiz v2 cutover changed sequence or id: {previous.publication_id}")
        entry = ledger.entries[previous.publication_id]
        untouched = GenericLedgerEntry(
            publication_id=previous.publication_id,
            provider_payload_sha256=previous.payload.provider_payload_sha256,
        )
        if entry.state == "pending":
            if entry != untouched:
                raise ValueError(f"future quiz v2 pending slot is not pristine: {previous.publication_id}")
            if current.scheduled_at <= as_of:
                raise ValueError(f"future quiz v2 pending slot is already due: {previous.publication_id}")
            pending.add(previous.publication_id)
            continue
        if entry.state not in {"published", "skipped"} or pending:
            raise ValueError(
                f"future quiz v2 cutover requires a terminal prefix and pristine pending suffix: {previous.publication_id}"
            )
        if current != previous:
            raise ValueError(f"future quiz v2 cutover altered terminal slot payload: {previous.publication_id}")
        if entry.state == "published":
            if (
                entry.message_id is None
                or entry.message_id in message_ids
                or entry.actual_chat_id != binding.chat_id
                or entry.actual_chat_username != binding.chat_username
                or entry.bot_id != binding.bot_id
                or entry.bot_username != binding.bot_username
                or entry.message_url != f"https://t.me/{binding.chat_username}/{entry.message_id}"
            ):
                raise ValueError(f"future quiz v2 receipt identity differs: {previous.publication_id}")
            message_ids.add(entry.message_id)
        elif entry != untouched.model_copy(update={"state": "skipped", "last_error": entry.last_error}):
            raise ValueError(
                f"future quiz v2 skipped slot contains unexpected dispatch evidence: {previous.publication_id}"
            )

    if not pending:
        raise ValueError("future quiz v2 cutover has no untouched future pending slots")

    entries = {}
    for previous, current in zip(old.items, rendered.items, strict=True):
        if previous.publication_id in pending:
            entries[previous.publication_id] = GenericLedgerEntry(
                publication_id=current.publication_id,
                provider_payload_sha256=current.payload.provider_payload_sha256,
            )
        else:
            entries[previous.publication_id] = ledger.entries[previous.publication_id].model_copy(deep=True)
    projected = GenericPublicationLedger.model_validate(
        {
            **ledger.model_dump(mode="json"),
            "release_id": rendered.release_id,
            "release_digest": rendered.digest,
            "entries": entries,
        }
    )
    verify_ledger_against_release(projected, rendered)
    return rendered, projected


def activate_future_series_v2_cutover(
    series_id: str,
    state_checkout: Path,
    *,
    confirm: str,
    as_of: datetime | None = None,
) -> GenericPublicationLedger:
    """Apply a separately authorized future v2 release to the isolated writer checkout."""
    if _FUTURE_SERIES_ID_RE.fullmatch(series_id) is None:
        raise ValueError("future quiz v2 activation requires Series 03–99")
    match = re.fullmatch(
        rf"ACTIVATE-QUIZ-V2:@lordchrist:{re.escape(series_id)}:(sha256:[0-9a-f]{{64}}):(sha256:[0-9a-f]{{64}})",
        confirm,
    )
    if match is None:
        raise ValueError("exact future v2 candidate and ledger snapshot confirmation required")
    expected_candidate, expected_snapshot = match.groups()
    path = state_checkout / series_ledger_relative_path(series_id)
    if path.is_symlink() or not path.is_file():
        raise ValueError("exact existing protected future quiz ledger required")
    raw = path.read_bytes()
    v2_spec_file = series_v2_spec_path(series_id)
    v2_runtime_file = series_v2_runtime_path(series_id)
    if v2_spec_file.is_symlink() or not v2_spec_file.is_file():
        raise ValueError("separately authorized future v2 spec is required")
    if v2_runtime_file.is_symlink() or not v2_runtime_file.is_file():
        raise ValueError("separately authorized future v2 runtime is required")
    v2_series = load_quiz_series(v2_spec_file)
    # Preserve activation's original v1 execution gate; only the standalone
    # read-only preview is exempt from execution authorization.
    validate_series(series_id, require_execution_authorized=True, release_version=1)
    candidate, projected = preview_future_series_v2_cutover(
        series_id,
        raw,
        expected_ledger_sha256=expected_snapshot,
        v2_series=v2_series,
        as_of=as_of or datetime.now(UTC),
    )
    if candidate.candidate_digest() != expected_candidate:
        raise ValueError("future v2 candidate differs from the exact confirmation")
    validate_series(series_id, require_execution_authorized=True, release_version=2)
    approved = load_quiz_release(v2_runtime_file)
    if not approved.release_authorized or approved.candidate_digest() != expected_candidate:
        raise ValueError("future v2 release is not separately authorized for the exact candidate")
    require_execution_not_held(approved)
    migrated = GenericPublicationLedger.model_validate(
        {**projected.model_dump(mode="json"), "release_digest": approved.digest}
    )
    verify_ledger_against_release(migrated, approved)
    if path.read_bytes() != raw:
        raise ValueError("protected future quiz ledger changed during cutover preparation")
    save_ledger(path, migrated)
    return migrated


def _active_forward_spec(series_id: str) -> tuple[LordchristQuizSeriesSpec, int]:
    """Load the spec that will actually run: the active v2 when pinned, else v1.

    The sealed v1 spec stays the historical record; once active-series.json
    binds the digest-pinned v2 successor, the continuation contract must check
    the calendar production will execute.
    """
    v2_spec_path = series_v2_spec_path(series_id)
    v2_runtime_path = series_v2_runtime_path(series_id)
    if v2_spec_path.is_file() and v2_runtime_path.is_file():
        try:
            activation = parse_evidence((QUIZ_DIR / "active-series.json").read_text(encoding="utf-8"))
            runtime = load_quiz_release(v2_runtime_path)
        except (OSError, ValueError):
            pass
        else:
            if (
                isinstance(activation, dict)
                and activation.get("series_id") == series_id
                and activation.get("release_digest") == runtime.digest
            ):
                return load_quiz_series(v2_spec_path), 2
    return load_quiz_series(series_spec_path(series_id)), 1


def check_sequential_continuation() -> dict[str, Any]:
    """Read-only verification of S05 -> S06 -> S07 non-burst sequence and honest HOLD state."""
    profile = load_channel_profile(PROFILE_PATH)
    binding = load_target_binding(BINDING_PATH, profile)
    moscow = ZoneInfo(profile.timezone)

    series_ids = (
        "lordchrist-quiz-series-05",
        "lordchrist-quiz-series-06",
        "lordchrist-quiz-series-07",
    )
    seen_ids: set[str] = set()
    seen_questions: set[str] = set()
    summaries: dict[str, dict[str, Any]] = {}

    for old_id in (
        "lordchrist-quiz-city-of-palms",
        "lordchrist-quiz-series-01",
        "lordchrist-quiz-series-02",
        "lordchrist-quiz-series-03",
        "lordchrist-quiz-series-04",
    ):
        old_items = (
            [load_quiz_spec(spec_path(old_id))]
            if old_id == "lordchrist-quiz-city-of-palms"
            else list(load_quiz_series(series_spec_path(old_id)).items)
        )
        for item in old_items:
            seen_ids.add(item.publication_id)
            seen_questions.add(" ".join(unicodedata.normalize("NFKC", item.question).casefold().split()))

    retired_spec = load_quiz_spec(spec_path("lordchrist-quiz-book-without-gods-name"))
    seen_ids.add(retired_spec.publication_id)
    seen_questions.add(" ".join(unicodedata.normalize("NFKC", retired_spec.question).casefold().split()))

    prev_last_date: date | None = None
    for sid in series_ids:
        spec, release_version = _active_forward_spec(sid)
        cand = build_series_candidate(profile, spec, binding, release_version=release_version)
        dates = [item.scheduled_at.astimezone(moscow).date() for item in spec.items]
        if len(set(dates)) != len(dates) or dates != sorted(dates) or (prev_last_date and dates[0] <= prev_last_date):
            raise ValueError(f"sequential continuation date/burst conflict in {sid}")
        prev_last_date = dates[-1]
        norm_questions = [" ".join(unicodedata.normalize("NFKC", it.question).casefold().split()) for it in spec.items]
        if any(it.publication_id in seen_ids for it in spec.items) or any(
            nq in seen_questions for nq in norm_questions
        ):
            raise ValueError(f"cross-series duplicate detected in {sid}")
        seen_ids.update(it.publication_id for it in spec.items)
        seen_questions.update(norm_questions)
        runtime_file = series_v2_runtime_path(sid) if release_version == 2 else series_runtime_path(sid)
        signoff_name = f"{sid}-v2-editorial-signoff.json" if release_version == 2 else f"{sid}-editorial-signoff.json"
        has_runtime = runtime_file.is_file()
        has_signoff = (QUIZ_DIR / signoff_name).is_file()
        authorized = bool(
            has_runtime
            and has_signoff
            and validate_series(sid, require_release_authorized=True, release_version=release_version)
        )
        summaries[sid] = {
            "candidate_digest": cand.candidate_digest(),
            "first_local_date": dates[0].isoformat(),
            "last_local_date": dates[-1].isoformat(),
            "items": len(spec.items),
            "runtime_present": has_runtime,
            "signoff_present": has_signoff,
            "release_authorized": authorized,
        }

    return {
        "sequential_non_burst_ok": True,
        "daily_verified_limit": profile.daily_verified_limit,
        "series": summaries,
    }


def check_future_quiz_history(series_id: str, release: GenericReleaseQueue, state_checkout: Path) -> None:
    """Check protected QUIZ history before a future series can be initialized.

    The caller must hold the existing channel writer lock and operate on the
    exact protected checkout. Equality detects the same normalized question in
    any historical state (including held or skipped), not semantically equivalent
    paraphrases. This check grants no authority.
    """
    match = re.fullmatch(r"lordchrist-quiz-series-(0[5-9]|[1-9][0-9])", series_id)
    if match is None or release.release_id not in {f"{series_id}-v1", f"{series_id}-v2"}:
        raise ValueError("quiz history check requires an exact future series release")
    if release.chat_id is None or release.target_binding_sha256 is None:
        raise ValueError("quiz history check requires an exact target binding")
    candidate_questions: set[str] = set()
    candidate_ids = {item.publication_id for item in release.items}
    for item in release.items:
        if not isinstance(item.payload, GenericPollPayload) or item.payload.poll_type != "quiz":
            raise ValueError("quiz successor requires native quiz payloads")
        question = " ".join(unicodedata.normalize("NFKC", item.payload.question).casefold().split())
        if question in candidate_questions:
            raise ValueError("quiz successor repeats a question")
        candidate_questions.add(question)

    # This retired one-off has a preserved spec but no known protected ledger.
    # Its unknown provider history is not evidence of non-publication; forbid
    # exact reuse without fabricating a receipt or a missing ledger.
    retired_id = "lordchrist-quiz-book-without-gods-name"
    retired_path = spec_path(retired_id)
    if retired_path.is_symlink() or not retired_path.is_file():
        raise ValueError("retired quiz source unavailable")
    retired_spec = load_quiz_spec(retired_path)
    if retired_spec.publication_id != retired_id:
        raise ValueError("retired quiz source identity differs")
    retired_question = " ".join(unicodedata.normalize("NFKC", retired_spec.question).casefold().split())
    if retired_id in candidate_ids or retired_question in candidate_questions:
        raise ValueError("quiz successor repeats a retired one-off question")

    number = int(match.group(1))
    history_ids = ["lordchrist-quiz-city-of-palms"] + [f"lordchrist-quiz-series-{i:02d}" for i in range(1, number)]
    predecessor = f"lordchrist-quiz-series-{number - 1:02d}"
    for old_id in history_ids:
        ledger_path = state_checkout / f"{STATE_LEDGER_PREFIX}/{old_id}-ledger.json"
        if ledger_path.is_symlink() or not ledger_path.is_file():
            raise ValueError(f"quiz historical ledger unavailable: {old_id}")
        if old_id == "lordchrist-quiz-city-of-palms":
            old_release = load_quiz_release(runtime_path(old_id))
        elif old_id == "lordchrist-quiz-series-04":
            old_release = load_quiz_release(select_series04_runtime(state_checkout))
        elif _FUTURE_SERIES_ID_RE.fullmatch(old_id) is not None:
            # History verification is identity-only: superseded historical
            # releases stay valid history without granting execution authority.
            old_release = load_quiz_release(_select_future_series_runtime_path(old_id, state_checkout))
        else:
            old_release = load_quiz_release(series_runtime_path(old_id))
        valid_release_ids = {f"{old_id}-v1"}
        if old_id == "lordchrist-quiz-series-04" or _FUTURE_SERIES_ID_RE.fullmatch(old_id) is not None:
            valid_release_ids.add(f"{old_id}-v2")
        if (
            old_release.release_id not in valid_release_ids
            or not old_release.release_authorized
            or old_release.project_key != release.project_key
            or old_release.channel_username.casefold() != release.channel_username.casefold()
            or old_release.chat_id != release.chat_id
        ):
            raise ValueError(f"quiz historical release differs from the exact channel: {old_id}")
        ledger = load_ledger(ledger_path, old_release)
        for item in old_release.items:
            entry = ledger.entries[item.publication_id]
            if item.publication_id in candidate_ids:
                raise ValueError("quiz successor repeats a historical publication identity")
            if entry.provider_effect == "may_exist" or entry.state in {"dispatching", "unknown"}:
                raise ValueError("quiz history contains an unresolved provider effect")
            if old_id == predecessor and entry.state not in {"published", "skipped"}:
                raise ValueError("quiz immediate predecessor is not terminal")
            if (
                old_id.startswith("lordchrist-quiz-series-")
                and int(old_id.rsplit("-", 1)[-1]) >= 5
                and entry.state not in {"published", "skipped"}
            ):
                # S05→S06→S07 is a chain, not just an immediate-parent check.
                raise ValueError(f"quiz predecessor chain is not terminal: {old_id}")
            if not isinstance(item.payload, GenericPollPayload) or item.payload.poll_type != "quiz":
                raise ValueError("quiz historical item is not a native quiz")
            question = " ".join(unicodedata.normalize("NFKC", item.payload.question).casefold().split())
            if question in candidate_questions:
                if entry.state == "published":
                    raise ValueError("quiz successor repeats a published question")
                raise ValueError("quiz successor repeats a held or skipped historical question")


def series_state_init(
    series_id: str, state_checkout: Path, *, quiz_execution: QuizRolloutExecution | None = None
) -> Path:
    _, release = _load_series_bundle(series_id)
    if quiz_execution is None:
        require_execution_not_held(release)
    else:
        require_execution_not_held(release, quiz_execution=quiz_execution)
    if re.fullmatch(r"lordchrist-quiz-series-(0[5-9]|[1-9][0-9])", series_id) and (
        release.channel_username.casefold() == "@lordchrist" or release.chat_id == -1001295216957
    ):
        check_future_quiz_history(series_id, release, state_checkout)
    ledger_path = state_checkout / series_ledger_relative_path(series_id)
    if ledger_path.exists():
        if series_id == "lordchrist-quiz-series-04":
            release = load_quiz_release(select_series04_runtime(state_checkout))
        load_ledger(ledger_path, release)
        return ledger_path
    if quiz_execution is None:
        ledger: GenericPublicationLedger = initialize_ledger(release)
    else:
        ledger = initialize_ledger(release, quiz_execution=quiz_execution)
    ledger_path.parent.mkdir(parents=True, exist_ok=True)
    ledger_path.write_text(ledger.model_dump_json(indent=2) + "\n", encoding="utf-8")
    return ledger_path


def series_state_check(series_id: str, state_checkout: Path) -> dict[str, int]:
    _, release = _load_series_bundle(series_id)
    ledger_path = state_checkout / series_ledger_relative_path(series_id)
    if not ledger_path.exists():
        raise ValueError("quiz series publication ledger is not initialized")
    if series_id == "lordchrist-quiz-series-04":
        release = load_quiz_release(select_series04_runtime(state_checkout))
    ledger = load_ledger(ledger_path, release)
    counts: dict[str, int] = {}
    for entry in ledger.entries.values():
        counts[entry.state] = counts.get(entry.state, 0) + 1
    return counts


def spec_path(publication_id: str) -> Path:
    directory = ARCHIVED_QUIZ_DIR if publication_id in RETIRED_ONE_OFF_IDS else QUIZ_DIR
    return directory / f"{publication_id}.json"


def runtime_path(publication_id: str) -> Path:
    directory = ARCHIVED_QUIZ_DIR if publication_id in RETIRED_ONE_OFF_IDS else QUIZ_DIR
    return directory / f"{publication_id}-runtime.json"


def ledger_relative_path(publication_id: str) -> str:
    return f"{STATE_LEDGER_PREFIX}/{publication_id}-ledger.json"


def load_quiz_spec(path: Path) -> LordchristQuizSpec:
    try:
        return LordchristQuizSpec.model_validate(parse_evidence(path.read_text(encoding="utf-8")))
    except (OSError, ValueError) as exc:
        raise ValueError(f"invalid lordchrist quiz spec {path}: {exc}") from exc


def load_quiz_release(path: Path) -> GenericReleaseQueue:
    try:
        return GenericReleaseQueue.model_validate(parse_evidence(path.read_text(encoding="utf-8")))
    except (OSError, ValueError) as exc:
        raise ValueError(f"invalid lordchrist quiz release {path}: {exc}") from exc


def spec_source_sha256(spec: LordchristQuizSpec) -> str:
    # exclude_defaults keeps the digest of already-published v1 specs stable
    # when new optional spec fields (e.g. layout) are introduced.
    canonical = json.dumps(
        spec.model_dump(mode="json", exclude_defaults=True), ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    return "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def build_poll_description(spec: LordchristQuizSpec) -> str | None:
    if spec.layout == "v2":
        # Clean format: nothing before voting — no intro, no hashtags, and no
        # scripture references that would hint at the answer in advance.
        return None
    description = (
        "🧠 Викторина по Библии\n\n"
        "Ответ и объяснение — сразу после голосования.\n\n"
        f"📖 {', '.join(spec.scripture_references)}\n\n"
        f"{spec.hashtags}"
    )
    if len(description) > 1024:
        raise ValueError("quiz poll description exceeds the Telegram limit")
    return description


def _requires_default_trainer_cta(profile: TelegramChannelProfile, publication_id: str) -> bool:
    """Require the Bible Bot link on every new @lordchrist quiz, never rewrite frozen history."""
    return (
        profile.project_key == "lord-god-strength"
        and profile.channel_username.casefold() == "@lordchrist"
        and publication_id not in RETIRED_ONE_OFF_IDS
        and not publication_id.startswith(_LEGACY_QUIZ_ITEM_PREFIXES)
    )


def _render_spec_poll(
    profile: TelegramChannelProfile,
    spec: LordchristQuizSpec,
    *,
    include_trainer_cta: bool = False,
) -> GenericPollPayload:
    if spec.trainer_cta or include_trainer_cta:
        return render_trainer_quiz_payload(
            profile,
            publication_id=spec.publication_id,
            question=spec.question,
            options=spec.options,
            correct_option_ids=(spec.correct_option_index,),
            explanation=spec.explanation,
            description=build_poll_description(spec),
        )
    return render_poll_payload(
        profile,
        publication_id=spec.publication_id,
        question=spec.question,
        options=spec.options,
        poll_type="quiz",
        correct_option_ids=(spec.correct_option_index,),
        explanation=spec.explanation,
        description=build_poll_description(spec),
    )


def build_quiz_candidate(
    profile: TelegramChannelProfile,
    spec: LordchristQuizSpec,
    binding: TelegramTargetBinding,
) -> GenericReleaseQueue:
    if binding.project_key != profile.project_key or binding.profile_sha256 != profile.digest:
        raise ValueError("quiz target binding differs from the selected channel profile")
    if binding.channel_username.casefold() != profile.channel_username.casefold():
        raise ValueError("quiz target binding channel differs from the selected channel profile")
    payload = _render_spec_poll(
        profile,
        spec,
        include_trainer_cta=_requires_default_trainer_cta(profile, spec.publication_id),
    )
    return GenericReleaseQueue(
        schema_name="video-channel-manager.telegram-release-queue",
        schema_version=1,
        release_id=f"{spec.publication_id}-v1",
        project_key=profile.project_key,
        channel_username=profile.channel_username,
        profile_sha256=profile.digest,
        timezone=profile.timezone,
        daily_verified_limit=profile.daily_verified_limit,
        target_binding_sha256=binding.digest,
        chat_id=binding.chat_id,
        bot_id=binding.bot_id,
        bot_username=binding.bot_username,
        release_authorized=False,
        items=(
            GenericReleaseItem(
                sequence=1,
                publication_id=spec.publication_id,
                scheduled_at=spec.scheduled_at,
                source_sha256=spec_source_sha256(spec),
                payload=payload,
            ),
        ),
    )


def build_quiz_runtime(
    profile: TelegramChannelProfile,
    spec: LordchristQuizSpec,
    binding: TelegramTargetBinding,
    *,
    reviewed_by: str,
    reviewed_at: datetime,
) -> GenericReleaseQueue:
    candidate = build_quiz_candidate(profile, spec, binding)
    # One-offs have no verified independent-review provenance contract yet.
    require_execution_not_held(candidate)
    return authorize_release_candidate(
        candidate,
        profile=profile,
        binding=binding,
        expected_candidate_sha256=candidate.candidate_digest(),
        reviewed_by=reviewed_by,
        reviewed_at=reviewed_at,
    )


def _load_bundle(publication_id: str) -> tuple[LordchristQuizSpec, GenericReleaseQueue]:
    spec = load_quiz_spec(spec_path(publication_id))
    if spec.publication_id != publication_id:
        raise ValueError("quiz spec publication_id differs from the requested publication")
    return spec, load_quiz_release(runtime_path(publication_id))


def _require_bundle_consistency(
    spec: LordchristQuizSpec,
    release: GenericReleaseQueue,
    profile: TelegramChannelProfile,
    binding: TelegramTargetBinding,
) -> None:
    candidate = build_quiz_candidate(profile, spec, binding)
    if len(release.items) != 1:
        raise ValueError("quiz runtime release must contain exactly one item")
    item = release.items[0]
    expected = candidate.items[0]
    if item.publication_id != spec.publication_id or item.source_sha256 != expected.source_sha256:
        raise ValueError("quiz runtime item differs from the reviewed spec")
    if item.payload.model_dump(mode="json") != expected.payload.model_dump(mode="json"):
        raise ValueError("quiz runtime payload differs from the payload rebuilt from the spec")
    if release.profile_sha256 != profile.digest or release.target_binding_sha256 != binding.digest:
        raise ValueError("quiz runtime release is not bound to the exact profile and target binding")
    if (release.chat_id, release.bot_id, release.bot_username) != (
        binding.chat_id,
        binding.bot_id,
        binding.bot_username,
    ):
        raise ValueError("quiz runtime release target fields differ from the target binding")


def validate_quiz(
    publication_id: str,
    *,
    require_release_authorized: bool = False,
    require_execution_authorized: bool = False,
) -> dict[str, object]:
    profile = load_channel_profile(PROFILE_PATH)
    binding = load_target_binding(BINDING_PATH, profile)
    spec, release = _load_bundle(publication_id)
    _require_bundle_consistency(spec, release, profile, binding)
    if (require_release_authorized or require_execution_authorized) and publication_id not in RETIRED_ONE_OFF_IDS:
        require_execution_not_held(release)
    if require_release_authorized or require_execution_authorized:
        candidate = build_quiz_candidate(profile, spec, binding)
        if not release.release_authorized or release.reviewed_candidate_sha256 != candidate.candidate_digest():
            raise ValueError("quiz runtime release is not authorized for the exact reviewed candidate")
    if require_execution_authorized and publication_id in RETIRED_ONE_OFF_IDS:
        raise ValueError("retired one-off quiz is historical evidence only; execution forbidden")
    if require_execution_authorized and not profile.provider_writes_authorized:
        raise ValueError("quiz channel profile is write-disabled")
    payload = release.items[0].payload
    return {
        "publication_id": publication_id,
        "payload_kind": getattr(payload, "poll_type", "poll"),
        "question": spec.question,
        "options": list(spec.options),
        "release_id": release.release_id,
        "release_authorized": release.release_authorized,
        "profile_sha256": release.profile_sha256,
    }


def state_init(publication_id: str, state_checkout: Path) -> Path:
    _, release = _load_bundle(publication_id)
    require_execution_not_held(release)
    ledger_path = state_checkout / ledger_relative_path(publication_id)
    if ledger_path.is_symlink():
        raise ValueError("quiz initialization requires a regular ledger path")
    pristine = initialize_ledger(release)
    if ledger_path.exists():
        snapshot = ledger_path.read_bytes()
        existing = _parse_quiz_ledger(snapshot)
        if existing.release_digest == release.digest:
            verify_ledger_against_release(existing, release)
            return ledger_path
        # A schedule-only correction may change the release digest, never the
        # card, payload, target identity, or any attempt or receipt evidence.
        if existing.model_copy(update={"release_digest": release.digest}) != pristine:
            raise ValueError("stale quiz ledger is not provably untouched for this publication")
        if ledger_path.read_bytes() != snapshot:
            raise ValueError("quiz ledger changed during initialization")
    if ledger_path.with_suffix(ledger_path.suffix + ".tmp").is_symlink():
        raise ValueError("quiz initialization refuses a linked temporary path")
    save_ledger(ledger_path, pristine)
    return ledger_path


def state_check(publication_id: str, state_checkout: Path, *, require_publishable: bool = False) -> None:
    _, release = _load_bundle(publication_id)
    ledger_path = state_checkout / ledger_relative_path(publication_id)
    if not ledger_path.exists():
        raise ValueError("quiz publication ledger is not initialized")
    ledger = load_ledger(ledger_path, release)
    if require_publishable:
        require_execution_not_held(release)
        entry = ledger.entries.get(publication_id)
        if entry is not None and entry.state == "published":
            raise ValueError("quiz publication is already published; replay is forbidden")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Reviewed one-off Bible-quiz lane for @lordchrist")
    sub = parser.add_subparsers(dest="command", required=True)

    build = sub.add_parser("build-runtime")
    build.add_argument("--publication-id", required=True)
    build.add_argument("--reviewed-by", required=True)
    build.add_argument("--reviewed-at", required=True)
    build.add_argument("--output", type=Path)

    validate = sub.add_parser("validate")
    validate.add_argument("--publication-id", required=True)
    validate.add_argument("--require-release-authorized", action="store_true")
    validate.add_argument("--require-execution-authorized", action="store_true")

    init = sub.add_parser("state-init")
    init.add_argument("--publication-id", required=True)
    init.add_argument("--state-checkout", type=Path, required=True)

    check = sub.add_parser("state-check")
    check.add_argument("--publication-id", required=True)
    check.add_argument("--state-checkout", type=Path, required=True)
    check.add_argument("--require-publishable", action="store_true")

    build_series = sub.add_parser("build-series-runtime")
    build_series.add_argument("--series-id", required=True)
    build_series.add_argument("--reviewed-by", required=True)
    build_series.add_argument("--reviewed-at", required=True)
    build_series.add_argument("--release-version", type=int, choices=[1, 2], default=1)
    build_series.add_argument("--output", type=Path)

    validate_series_cmd = sub.add_parser("validate-series")
    validate_series_cmd.add_argument("--series-id", required=True)
    validate_series_cmd.add_argument("--require-release-authorized", action="store_true")
    validate_series_cmd.add_argument("--require-execution-authorized", action="store_true")
    validate_series_cmd.add_argument("--release-version", type=int, choices=[1, 2], default=1)

    series_init = sub.add_parser("series-state-init")
    series_init.add_argument("--series-id", required=True)
    series_init.add_argument("--state-checkout", type=Path, required=True)

    history_check = sub.add_parser("check-series-history")
    history_check.add_argument("--series-id", required=True)
    history_check.add_argument("--state-checkout", type=Path, required=True)

    series_check = sub.add_parser("series-state-check")
    series_check.add_argument("--series-id", required=True)
    series_check.add_argument("--state-checkout", type=Path, required=True)

    preview = sub.add_parser("preview-series04-trainer-successor")
    preview.add_argument("--ledger", type=Path, required=True)
    preview.add_argument("--expected-ledger-sha256", required=True)
    preview.add_argument("--as-of", required=True)

    select_series04 = sub.add_parser("select-series04-runtime")
    select_series04.add_argument("--state-checkout", type=Path, required=True)

    activate_series04 = sub.add_parser("activate-series04-trainer-successor")
    activate_series04.add_argument("--state-checkout", type=Path, required=True)
    activate_series04.add_argument("--confirm", required=True)

    select_future = sub.add_parser("select-future-runtime")
    select_future.add_argument("--series-id", required=True)
    select_future.add_argument("--state-checkout", type=Path, required=True)

    activate_future_v2 = sub.add_parser("activate-future-v2-cutover")
    activate_future_v2.add_argument("--series-id", required=True)
    activate_future_v2.add_argument("--state-checkout", type=Path, required=True)
    activate_future_v2.add_argument("--confirm", required=True)
    activate_future_v2.add_argument("--as-of", default=None)

    sub.add_parser("check-sequential-continuation")

    args = parser.parse_args(argv)
    if args.command == "build-runtime":
        profile = load_channel_profile(PROFILE_PATH)
        binding = load_target_binding(BINDING_PATH, profile)
        spec = load_quiz_spec(spec_path(args.publication_id))
        reviewed_at = datetime.fromisoformat(args.reviewed_at)
        runtime = build_quiz_runtime(profile, spec, binding, reviewed_by=args.reviewed_by, reviewed_at=reviewed_at)
        output = args.output or runtime_path(args.publication_id)
        output.write_text(runtime.model_dump_json(indent=2) + "\n", encoding="utf-8")
        print(json.dumps({"runtime": str(output), "candidate_sha256": runtime.reviewed_candidate_sha256}))
    elif args.command == "validate":
        result = validate_quiz(
            args.publication_id,
            require_release_authorized=args.require_release_authorized,
            require_execution_authorized=args.require_execution_authorized,
        )
        print(json.dumps(result, ensure_ascii=False))
    elif args.command == "state-init":
        print(state_init(args.publication_id, args.state_checkout))
    elif args.command == "state-check":
        state_check(args.publication_id, args.state_checkout, require_publishable=args.require_publishable)
        print("quiz state is initialized; publication authority has not been established")
    elif args.command == "build-series-runtime":
        profile = load_channel_profile(PROFILE_PATH)
        binding = load_target_binding(BINDING_PATH, profile)
        spec_file = (
            series_v2_spec_path(args.series_id) if args.release_version == 2 else series_spec_path(args.series_id)
        )
        series = load_quiz_series(spec_file)
        reviewed_at = datetime.fromisoformat(args.reviewed_at)
        runtime = build_series_runtime(
            profile,
            series,
            binding,
            reviewed_by=args.reviewed_by,
            reviewed_at=reviewed_at,
            release_version=args.release_version,
        )
        default_output = (
            series_v2_runtime_path(args.series_id) if args.release_version == 2 else series_runtime_path(args.series_id)
        )
        output = args.output or default_output
        output.write_text(runtime.model_dump_json(indent=2) + "\n", encoding="utf-8")
        print(json.dumps({"runtime": str(output), "candidate_sha256": runtime.reviewed_candidate_sha256}))
    elif args.command == "validate-series":
        result = validate_series(
            args.series_id,
            require_release_authorized=args.require_release_authorized,
            require_execution_authorized=args.require_execution_authorized,
            release_version=args.release_version,
        )
        print(json.dumps(result, ensure_ascii=False))
    elif args.command == "series-state-init":
        print(series_state_init(args.series_id, args.state_checkout))
    elif args.command == "check-series-history":
        _, release = _load_series_bundle(args.series_id)
        check_future_quiz_history(args.series_id, release, args.state_checkout)
        print("quiz history check passed; this does not authorize publication")
    elif args.command == "series-state-check":
        counts = series_state_check(args.series_id, args.state_checkout)
        print(json.dumps({"series_id": args.series_id, "ledger_states": counts}, ensure_ascii=False))
    elif args.command == "preview-series04-trainer-successor":
        candidate, projected = preview_series04_trainer_successor(
            args.ledger.read_bytes(),
            expected_ledger_sha256=args.expected_ledger_sha256,
            as_of=datetime.fromisoformat(args.as_of),
        )
        print(
            json.dumps(
                {
                    "preview_only": True,
                    "execution_authorized": False,
                    "source_ledger_sha256": args.expected_ledger_sha256,
                    "candidate_sha256": candidate.candidate_digest(),
                    "candidate": candidate.model_dump(mode="json"),
                    "projected_ledger": projected.model_dump(mode="json"),
                },
                ensure_ascii=False,
            )
        )
    elif args.command == "select-series04-runtime":
        print(select_series04_runtime(args.state_checkout))
    elif args.command == "activate-series04-trainer-successor":
        migrated = activate_series04_trainer_successor(args.state_checkout, confirm=args.confirm)
        print(json.dumps({"release_id": migrated.release_id, "release_digest": migrated.release_digest}))
    elif args.command == "select-future-runtime":
        print(select_future_series_runtime(args.series_id, args.state_checkout))
    elif args.command == "activate-future-v2-cutover":
        migrated = activate_future_series_v2_cutover(
            args.series_id,
            args.state_checkout,
            confirm=args.confirm,
            as_of=datetime.fromisoformat(args.as_of) if args.as_of else None,
        )
        print(json.dumps({"release_id": migrated.release_id, "release_digest": migrated.release_digest}))
    elif args.command == "check-sequential-continuation":
        print(json.dumps(check_sequential_continuation(), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
