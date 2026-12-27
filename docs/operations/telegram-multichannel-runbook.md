# Generic multi-channel Telegram publisher runbook

Status: additive foundation on `main`; legacy `@lordchrist` production remains unchanged.

## Goal

One Telegram code path should be reusable for multiple channels without ever guessing a target or sharing publication state between channels. A new channel is represented by an immutable channel profile plus a reviewed release artifact. Provider writes remain impossible until both artifacts explicitly authorize them and a fresh exact target proof succeeds.

## Separation model

Each channel has its own:

- `project_key` and exact `@channel_username`;
- `publication_id_prefix`;
- timezone and daily verified limit;
- GitHub secret/variable names for bot and target identity;
- state branch and concurrency group;
- reviewed release queue and release digest;
- publication ledger and durable intent history.

The generic code does not use a global Telegram target. Every provider payload and target proof is bound to the selected profile SHA-256.

## Channel write authority (checked, not remembered)

`provider_writes_authorized` is mutable state of one profile, so this page does not restate it.
The answer lives in [`channel-write-authority.json`](channel-write-authority.json), derived from
the profiles and their pinned target bindings and compared with them by
`tests/test_channel_write_authority.py` in both directions.

| Profile | Project | Target | State ref | `provider_writes_authorized` |
| --- | --- | --- | --- | --- |
| `content/telegram/channels/legendary-poet.json` | `legendary-poet` | `@thelegendarypoet` | `state/legendary-poet-telegram` | `true` |
| `content/telegram/channels/lordchrist.json` | `lord-god-strength` | `@lordchrist` | `state/lordchrist-telegram` | `false` |
| `content/telegram/channels/lordchrist-rich.json` | `lord-god-strength` | `@lordchrist` | `state/lordchrist-telegram` | `true` |
| `content/telegram/channels/lordchrist-shorts-v1.json` | `lord-god-strength` | `@lordchrist` | `state/lordchrist-telegram` | `true` |
| `content/telegram/channels/hymnsforgod.json` | `lord-god-strength` | `@hymnsforgod` | `state/lordchrist-telegram` | `false` |
| `content/telegram/channels/milovi-cake.json` | `milovi-cake` | `@MiloviCake` | `state/milovi-cake-telegram` | `true` |
| `content/telegram/channels/svodka.json` | `svodka` | `@deep_info_life` | `state/svodka-telegram` | `true` |

The flag belongs to a profile, not to a channel: `@lordchrist` has multiple profiles and they
disagree on purpose — the legacy quote queue is closed, the historical rich editorial is open.
Read the row for the exact profile a workflow loads.

A true flag is one gate among several. This page previously said Svodka was
`provider_writes_authorized=false` while `content/telegram/channels/svodka.json` had been `true`
since the reviewed rollout, which is precisely the kind of sentence that stops being true
without anything failing. The table above cannot drift: it is compared with the profiles on
every CI run.

## Content lifecycle

```text
web / primary-source research
        ↓
draft editorial queue (write-disabled)
        ↓
strict validation + deterministic provider rendering
        ↓
release candidate (write-disabled, exact payload hashes)
        ↓
human review / immutable authorized release
        ↓
read-only exact bot + channel preflight
        ↓
initialize isolated release ledger
        ↓
manual exact publication_id canary
        ↓
verify returned chat/message/poll and persist receipt
        ↓
only then permit scheduled strict-order execution
```

Search results and AI output are never provider input by themselves. A scheduled job can only consume an already reviewed immutable release.

## Provider payloads

`sendMessage` and `sendPoll` are separate deterministic payload types. Polls follow the current Telegram Bot API contract used by the generic transport: quiz answers are represented by `correct_option_ids`; the Svodka poll description can expose source attribution while the provider payload remains hash-bound.

Mutation transport retries are disabled. If the provider response is ambiguous after a mutation attempt, the durable ledger must remain `unknown/may_exist`; the strict queue then blocks rather than blindly retrying and risking a duplicate.

## Target proof

Before any mutation, preflight resolves all of the following independently:

1. bot token via `getMe` → exact expected bot ID and username;
2. numeric channel ID via `getChat`;
3. public `@username` via a second `getChat` → same exact channel;
4. exact bot membership via `getChatMember(chat_id, bot_id)` with matching member bot identity and administrator/creator status;
5. `can_post_messages` permission.

The resulting proof is profile-bound and short-lived. A stale proof cannot prepare a dispatch.

## Release and ledger gates

A generic dispatch requires all of these to be true at the same time:

- profile `provider_writes_authorized=true`;
- release `release_authorized=true` with reviewer and timezone-aware review timestamp;
- release profile digest exactly equals the selected profile digest;
- ledger digest/coverage exactly equals the immutable release;
- fresh exact target proof matches project/channel/bot;
- exact GitHub run ID, run attempt and code/workflow SHAs are present;
- manual publish names the strict-next `publication_id`, or scheduled item is already due;
- scheduled runs use attempt 1 only;
- scheduled production has a verified manual canary for the same chat and bot;
- the channel's daily verified quota is not exhausted.

Preparing a dispatch first persists `dispatching/may_exist` with an intent ID and exact execution provenance. Only a verified Telegram receipt can transition that entry to `published/verified`.

## Adding another Telegram channel

Do not copy hard-coded provider logic. Add a new profile under `content/telegram/channels/`, give it a unique state branch/concurrency group/credential namespace, validate its content with an editorial adapter, and freeze a generic release candidate. The provider transport, release model and durable ledger remain shared.

A thin channel workflow may map that profile's GitHub Secrets/Variables into the generic CLI. Credentials are never stored in profile files or queues.

## Svodka rollout state

The Svodka workflow `.github/workflows/svodka-telegram-preflight.yml` currently supports validation, deterministic preview, write-disabled release-candidate construction and read-only exact target preflight only. It has no schedule and no provider mutation step.

Do not create or enable a live schedule until the exact target/bot variables exist, read-only preflight has passed, a reviewed authorized release has been frozen, an isolated ledger exists, and one exact manual canary is verified.
