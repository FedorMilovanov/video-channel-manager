# YouTube Posts API Pilot — The Legendary Poet

**Status:** PREPARED DRAFT · NOT SUBMITTED · NO Posts API calls made  
**Prepared:** 1 December 2026  
**Owner:** Fedor Milovanov  
**API client:** Video Channel Manager (VCM), privately operated local CLI  
**Scope:** one exact channel; read-only `posts.list` only

## 1. Executive decision

Prepare a request for Google to evaluate the existing VCM Google Cloud project for the YouTube Posts API pilot, limited to reading Community posts owned by The Legendary Poet.

This is a **new API use case**. The existing VCM quota approval does not grant Posts API access and must not be represented as doing so.

The public Posts API documentation says that Posts methods are currently limited to selected launch partners / approved Google Cloud projects, with broader general availability planned for 2027. The `posts.list` method has its own **Post List Queries** quota, separate from the ordinary YouTube Data API quota.

The current public Audit and Quota Extension Form does not list `posts.list` or the Post List Queries bucket. Its request-type choices and quota fields do not cleanly express a request for pilot allowlisting without changing the existing default quota. Therefore:

- Do not submit a misleading or incomplete form.
- First ask YouTube API Services to confirm the correct intake route for a new `posts.list` pilot use case and its separate quota bucket.
- If Google confirms that the audit form is the correct route, resubmit the compliance audit with this dossier and the exact pilot request.
- Do not call `posts.list` until the project is explicitly allowlisted and the required quota is confirmed.

## 2. Exact project and target identity

| Field | Value | Evidence / qualification |
|---|---|---|
| VCM project key | `legendary-poet` | Repository identity registry |
| YouTube channel | The Legendary Poet / `@TheLegendaryPoet` | Repository identity registry |
| Exact channel ID | `UC-78ys2S3cQ3lpqgXfo-SvQ` | Canonical project identity; use this ID, never the handle alone |
| OAuth alias | `legendary-poet` | Repository identity registry |
| Google Cloud project ID | `video-channel-manager` | Recorded in repository operational evidence; verify in Cloud Console before submission |
| Google Cloud project number | `1067074369047` | Confirmed in Google's 24 Nov 2026 approval email and VCM quota runbook |
| API client name | `Video Channel Manager` | Public README / existing compliance submission |
| API client type | Privately operated local CLI | No public hosted product or demo login established |

Canonical identity source: [project identity registry](project-identity-registry.md).

### Existing quota approval — strictly limited

On 24 November 2026, Google approved project `1067074369047` for a 110,000-unit daily default quota for six months, based on the previously submitted VCM use case. The approval explicitly says a new quota request is required if the use case changes.

The grant is not Posts API approval. It does not establish a Post List Queries allocation or pilot allowlisting. The Console screenshot recorded in [Issue #795, comment 7148907683](https://github.com/FedorMilovanov/video-channel-manager/issues/795#issuecomment-7148907683) is historical evidence of the ordinary quota at the time of capture, not a current remaining-balance reading.

## 3. Official Posts API facts

Sources:

- [Posts resource](https://developers.google.com/youtube/data/reference/rest/v3/posts)
- [Posts: list](https://developers.google.com/youtube/data/reference/rest/v3/posts/list)
- [YouTube Data API revision history](https://developers.google.com/youtube/data/revision_history)
- [YouTube API Services Developer Policies](https://developers.google.com/youtube/terms/developer-policies)

Documented method:

- HTTP method and endpoint: `GET https://www.googleapis.com/youtube/v3/posts`
- Required: `part`
- Exactly one filter: `channelId` or `postId`
- `maxResults`: 1–50; default 20; applies to `channelId`
- `pageToken`: continue pagination for a channel query
- Quota cost: 1 unit per request, charged to the separate **Post List Queries** bucket
- Authorized owners/managers can retrieve their channel's posts, including scheduled and archived posts
- A public, unauthenticated request can retrieve only published public posts
- Documented OAuth scopes include `youtube.readonly`, `youtubepartner`, `youtube`, and `youtube.force-ssl`

The API reference lists `id`, `snippet`, `statistics`, `attachments`, and `status` as available parts. The initial proposed request deliberately excludes `statistics` and `attachments`.

## 4. Proposed narrow use case

### Purpose

Provide the channel owner with a reliable, read-only view of Community posts returned for the exact The Legendary Poet channel. The feature will display only the fields returned by `posts.list` so the owner can inspect source records, including scheduled and archived posts visible only to the owner. It will not compare API Data with separate local records or create derived data.

The tool will support:
- listing posts for the exact owner channel;
- displaying the exact post ID, channel ID, text, publication timestamp, and processing/publication/archive status returned by the API;
- following the API's `nextPageToken` to display subsequent pages;
- presenting those source-returned fields in a local, owner-only view without computed summaries or derived classifications.

This is an owner-operated creator workflow. It is not a public directory, analytics service, social listening product, data broker, or third-party channel monitoring service.

### Proposed request shape

```http
GET https://www.googleapis.com/youtube/v3/posts
  ?part=id,snippet,status
  &channelId=UC-78ys2S3cQ3lpqgXfo-SvQ
  &maxResults=50
```

Continue only with the returned `nextPageToken` when needed. Use the same exact `channelId` for every page.

Initial fields:
- `id`
- `snippet.channelId`
- `snippet.textDisplay`
- `snippet.publishTime`
- `status.processingStatus`
- `status.publishingStatus`
- `status.archiveState`

Do **not** request `statistics` or `attachments` in the initial pilot scope. Do not download or cache post images or other audiovisual content.

### Explicit exclusions

The requested capability does not include:
- `posts.insert`
- `posts.update`
- `posts.delete`
- `posts.imageUpload`
- publishing, scheduling, editing, archiving, deleting, or uploading any post;
- reading other creators' non-public data or other channels;
- public display, resale, advertising, profiling, or third-party distribution of authorized post data;
- cross-content-owner aggregation;
- statistics, analytics, or any new or derived data or metrics based on API Data;
- comparison of API Data with local editorial records or other sources, discrepancy flags, scoring, classifications, or derived reports;
- copying or downloading audiovisual content.

Any future expansion beyond this exact read-only scope requires a separate owner decision and Google's prior approval where required.

## 5. Data handling and policy controls

The proposed Posts API response is Authorized Data when it contains owner-only scheduled or archived posts. The VCM privacy-policy draft must describe this new purpose before the feature is enabled, and the authorizing user must accept the updated policy before access.

Proposed controls:
1. Bind every request to `project_key=legendary-poet` and channel ID `UC-78ys2S3cQ3lpqgXfo-SvQ`.
2. Use the canonical official YouTube API client only.
3. Keep returned post data local and visible only to the authorizing owner and agents expressly approved by that owner.
4. Store only the fields listed in Section 4.
5. Refresh or delete stored post data within 30 calendar days; do not retain post text or other non-statistical API data indefinitely.
6. On revocation or a deletion request, delete associated locally stored data as soon as possible and within the applicable policy deadline (7 calendar days for user-requested deletion; follow the policy's revocation-specific requirements).
7. Do not download or store post images or audiovisual content.
8. Do not use API Data to train models, target advertising, profile viewers, or create new or derived data or metrics. Do not compare API Data with local editorial records or generate discrepancy flags, classifications, scores, or derived reports.
9. Preserve a clear route for privacy questions and deletion requests. The current Privacy Policy provides a GitHub issue/contact route and asks requesters to obtain a private contact method. Confirm that Google accepts this route; a public email is optional and must not be added without owner approval.

Policy references:
- [Developer Policies — privacy, revocation, Authorized Data and 30-day refresh/deletion](https://developers.google.com/youtube/terms/developer-policies)
- [YouTube API Services Terms](https://developers.google.com/youtube/terms/api-services-terms-of-service)
- [Google Privacy Policy](https://policies.google.com/privacy)

The proposed privacy and terms language is in:
- [Posts Pilot privacy-policy addendum](legendary-poet-posts-pilot-privacy-policy-addendum.md)
- [Posts Pilot terms addendum](legendary-poet-posts-pilot-terms-addendum.md)

These are drafts only. The live `PRIVACY.md` and `TERMS.md` have not been changed by this PR.

## 6. Eligibility and submission-route assessment

### Pilot access

The Posts resource documentation states that the methods are restricted to selected launch partners / approved Cloud projects and that broader general availability is planned for 2027. The documentation does not publish an application link, eligibility checklist, or a separate pilot-enrollment form.

A public YouTube Help Community question on 25 November 2026 asks how to request access to the same pilot; the page available during this review does not provide a verified official answer. Do not treat community posts as policy or as an application route.

### Existing Google correspondence and audit-form route

The 24 November approval email explicitly says **do not reply to that email** and points to the applicable YouTube API forms: the Quota Request Form, YouTube Researcher Program Form, Appeals Form, and Change of Control Form. The Researcher Program, Appeals, and Change of Control routes do not match this creator-owned pilot request. The only potentially relevant listed route is the [YouTube API Services Audit and Quota Extension Form](https://support.google.com/youtube/contact/yt_api_form?hl=en).

The [current Audit and Quota Extension Form](https://support.google.com/youtube/contact/yt_api_form?hl=en) currently offers:
- a compliance audit to request additional quota; or
- a compliance audit to keep current quota when YouTube has requested a re-audit.

The project has an existing 110,000-unit ordinary quota grant. The public form's endpoint selector does not list `posts.list` and does not expose a Post List Queries quota field. Its standard quota fields refer to the ordinary quota and the listed legacy/granular methods.

The form also requires legal identity and address details, a public API-client URL, a primary contact, a privacy-policy URL, use-case and audience selections, evidence, and mandatory legal attestations.

**Decision:** the audit form is the only potentially relevant route named in the approval email, and YouTube's policy requires prior approval when an API Client's use case changes. However, the public form does not list Posts methods or the separate Posts quota bucket. Do not reply to the approval email. Do not submit a misleading form; first obtain confirmation of how to represent the Posts pilot and its separate quota through the applicable form or its supporting-materials route. Do not choose an inaccurate quota amount or attest to an inaccurate request type.

### Eligibility risk

The form says applicants must demonstrate significant independent value to the YouTube ecosystem and its users. VCM is currently a privately operated owner-only CLI. The proposed value is real for the creator-owner, but the wider ecosystem benefit is limited. Do not claim external customers, public availability, or broad user impact that does not exist. Ask Google whether a creator-owned internal tool qualifies for the pilot before investing in a full resubmission.

### Additional policy gate for a locally installed CLI

The current YouTube Developer Policies require non-website API Clients, including installed applications, to be capable of being remotely updated to use the latest YouTube API Services versions. VCM is a locally installed CLI. The public README documents a local editable installation, but the reviewed material does not yet demonstrate a supported remote-update mechanism or its user-facing update path. A public GitHub source repository alone is not evidence that an installed client can be remotely updated. Before submission, document and verify the actual update path, or ask YouTube API Services whether maintainer-driven updates from the repository satisfy this requirement for a private owner-operated CLI. Do not claim this policy gate is satisfied until verified.

## 7. Proposed application narrative — draft wording

### What the API Client does

Video Channel Manager is a privately operated, locally installed command-line application used by its owner for authorized YouTube channel administration and media organization. The proposed new capability is limited to read-only retrieval and display of Community posts from one exact owner-managed channel, The Legendary Poet (`UC-78ys2S3cQ3lpqgXfo-SvQ`). It will use the documented `posts.list` method and display only the source-returned post IDs, text, publication times, and publication/archive status in a local owner-only view. It will not compare API Data with local editorial records, calculate derived data, or generate discrepancy reports. It will not publish, edit, delete, schedule, or upload posts or images. It does not monitor third-party channels, sell data, serve advertisements, or provide public access to authorized post data.

### Value to the user

The immediate user is the channel owner. The feature would provide a single local, read-only view of the exact source-returned Community post fields for the owner's channel, including scheduled and archived posts visible only to the owner. It is a presentation of API Data for direct owner inspection, not a reconciliation, analytics, classification, or derived-reporting tool. The tool does not claim to provide a public service or third-party creator analytics.

### Requested pilot access

Please evaluate whether Google Cloud project `1067074369047` can be allowlisted for the read-only `posts.list` pilot for the exact channel above. Please confirm the correct process and the separate Post List Queries quota allocation. No increase to the existing ordinary 110,000-unit default quota is requested in this proposal.

## 8. Evidence inventory

| Evidence | Status | What it proves / does not prove |
|---|---|---|
| Google approval email, 24 Nov 2026 | VERIFIED | Project 1067074369047 received 110,000 ordinary daily units for six months for the previously submitted use case only |
| Console screenshot referenced in [#795 comment 7148907683](https://github.com/FedorMilovanov/video-channel-manager/issues/795#issuecomment-7148907683) | VERIFIED, HISTORICAL | Ordinary quota at screenshot time; not current remaining balance and not Posts access |
| Canonical channel identity | VERIFIED IN REPOSITORY | Exact target channel ID and project key |
| Existing VCM compliance screencast | AVAILABLE, SCOPE-LIMITED | [2:46 CLI recording](https://github.com/FedorMilovanov/video-channel-manager/releases/download/youtube-api-compliance-review-evidence-20261113/Video_Channel_Manager_Real_CLI_YouTube_API_Reviewer_20261113.mp4) demonstrates the existing metadata/subtitle workflow, not Posts API |
| Existing public Privacy Policy and Terms | AVAILABLE, UPDATE REQUIRED | Public URLs exist; proposed Posts-specific wording is drafted separately |
| Posts API method documentation | VERIFIED | Method, fields, scopes, pagination, pilot status and separate quota |
| Posts Pilot architecture / flow | DRAFTED BELOW | Describes proposed flow; not a live implementation |
| Posts-specific end-to-end screencast | NOT AVAILABLE | Cannot be recorded truthfully before pilot access and implementation |
| Current OAuth scope/token state for alias `legendary-poet` | HISTORICAL EVIDENCE ONLY | Prior owner evidence recorded `youtube.force-ssl`; current token path, grant and refresh state must be rechecked before any live call |
| Current Google Console Post List Queries allocation | UNKNOWN | Must be confirmed by Google |
| Public privacy contact address | OWNER CONFIRMATION REQUIRED | Do not publish a personal email without approval |
| Legal identity/address and form attestations | OWNER CONFIRMATION REQUIRED | Never infer from IP location, VPN, profile, or old chat context |

### Existing compliance recording

The existing [review release](https://github.com/FedorMilovanov/video-channel-manager/releases/tag/youtube-api-compliance-review-evidence-20261113) contains the actual VCM CLI compliance recording and the policy links used in the prior review. It is useful baseline evidence for the existing API Client. It is **not** evidence that the Posts feature already works.

## 9. Proposed architecture and user flow

```mermaid
flowchart TD
    A[Owner explicitly selects The Legendary Poet] --> B[Exact project and channel guard]
    B --> C[OAuth authorization already granted to VCM]
    C --> D[Official GET posts.list only]
    D --> E[Local temporary snapshot: id, snippet, status]
    E --> F[Display source-returned fields]
    F --> G[Owner-only post list]
    G --> H[Refresh or delete API data within 30 days]
    D -. forbidden .-> X[No insert, update, delete, imageUpload]
```

No provider request is made by this documentation package. The first live request must be a separate, owner-authorized, bounded read-only operation after written pilot approval and confirmation of the separate quota.

## 10. Owner confirmations required before submission

- [ ] Confirm the exact legal applicant name and whether the application is as an individual.
- [ ] Provide the real legal/contact address required by the form. Do not use an inferred country or VPN location.
- [ ] Confirm which Google Account is used to sign in to the Cloud Console for project 1067074369047.
- [ ] Confirm the Google Cloud Console contact email and whether to retain the existing GitHub private-contact route in the Privacy Policy or publish a separate contact address.
- [ ] Confirm whether the public GitHub repository is acceptable as the API Client's primary access URL for a local CLI.
- [ ] Confirm the current Cloud Console project ID and project number before submission.
- [ ] Confirm whether Google has a named representative; none is recorded in the available correspondence.
- [ ] Review and accept any updated Privacy Policy / Terms before the Posts feature is enabled.
- [ ] Personally review and tick all Google legal, accuracy, data-processing, and support-recording attestations.
- [ ] Approve the final form request type and quota wording only after Google confirms the pilot intake route.

## 11. Stop conditions

Stop without submission or API calls if:
- Google has not confirmed the correct pilot enrollment route;
- the form requires a quota amount that cannot truthfully represent the separate Post List Queries bucket;
- the exact applicant identity, address, or contact details are uncertain;
- the privacy-policy contact path is not acceptable to the owner;
- Google says the private owner-only use case is not eligible;
- the project is not explicitly allowlisted;
- the current OAuth authorization or exact target identity cannot be verified.

**Completion state:** documentation package prepared; Google pilot access not requested/submitted; Posts API not called; no provider data read or changed.
