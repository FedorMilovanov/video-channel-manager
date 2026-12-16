# YouTube owner API: Windows transport and signed thumbnail diagnostics

Scope: MAX VCM and all successor operators. See [handoff #903](https://github.com/FedorMilovanov/video-channel-manager/issues/903#issuecomment-7769431121).

- Use the official VCM YouTube client, canonical project/account/channel and exact video ID; preserve scheduling, status, audience, language, category, license and thumbnail. Use one reviewed mutation and an independent readback. Do not retry an uncertain PUT.
- Distinguish provider OAuth rejection, quota exhaustion, transport failure and app tool approval. A connection reset does not prove a revoked token. Confirm OAuth error before reauthorizing.
- On 16 Dec 2026 Windows HTTPX inherited the system proxy and failed with WinError 10054 even on an unauthenticated Google HTTPS probe. The same probe without the inherited proxy and the official owner channels/recent/exact GET with process-local NO_PROXY succeeded. Where direct Google access is authorized by the network owner, a temporary process-local setting for oauth2.googleapis.com,www.googleapis.com is a diagnostic/recovery option, not a global network change or a way around required network controls. Do not log credentials or change OS/VPN settings.
- Commander tool blocks: use its supported Review → Run confirmation; no encoding, splitting or alternate execution route to evade a block.
- Exact owner thumbnail URLs can carry rotating signed query data. The observed expiry-only sqp protobuf shape (field 1, varint Unix timestamp) and paired rs signature are a narrow metadata comparison case. Unknown parameters, formats, hosts, paths, thumbnail keys, dimensions and all other protected fields remain strict. This does not certify image-byte equality and never authorizes replacing a thumbnail. Retain the full raw snapshots in the journal. If the format is unknown, stop and investigate.
- TLP policy remains Russian master / no English metadata / multilingual captions. Preserve non-English locales; avoid re-upload and publication changes. Record the unresolved exact video in MAX succession handoff until actual independent verification.

The incident target xLxvXNbVxN8 was not mutated by the failing migration. This document and tests do not claim a live metadata update.
