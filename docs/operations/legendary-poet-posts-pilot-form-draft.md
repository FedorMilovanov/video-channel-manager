# YouTube Posts API Pilot — Google form draft

**Status:** DRAFT ONLY · DO NOT SUBMIT UNTIL THE INTAKE ROUTE IS CONFIRMED  
**API client:** Video Channel Manager  
**Target:** The Legendary Poet, `UC-78ys2S3cQ3lpqgXfo-SvQ`  
**Google Cloud project number:** `1067074369047`

This is a field-by-field preparation sheet for the current [YouTube API Services Audit and Quota Extension Form](https://support.google.com/youtube/contact/yt_api_form?hl=en). The live form was reviewed on 1 December 2026.

## A. Critical form mismatch

The current public form:
- offers only “Complete a compliance audit to request for additional quota” and “Complete a compliance audit to keep current quota (requested to complete re-audit)”;
- does not list `posts.list` in the endpoint selector;
- does not expose the separate **Post List Queries** quota bucket;
- requires a daily quota selection and numeric quota details;
- requires legal and policy attestations.

The existing project has a 110,000-unit ordinary quota grant for the previously approved use case. Do not select “No change / Default quota (10k quota points)” as if 10,000 were the current project allocation. Do not enter a made-up Posts quota amount. First obtain Google's instruction on how to express pilot allowlisting and Post List Queries allocation in this form.

The first request-type option may be the relevant route because a separate Posts quota is being requested, but **do not select it until Google confirms**. The second option is for a re-audit requested by YouTube and is not the known current situation.

## B. Proposed field values

Legend:
- **CONFIRMED** — supported by current repository records or the existing Google correspondence.
- **CANDIDATE** — plausible, but must be verified before submission.
- **OWNER INPUT** — must be supplied or approved by the owner.
- **BLOCKED** — no truthful value can be entered until Google clarifies the route.

### Section 1 — Request Type

The 24 November approval email says **do not reply** and points to the applicable forms. Of those links, only the API Quota Request Form appears relevant to a changed API use case; the Researcher Program, Appeals, and Change of Control forms do not fit this request.

| Form field | Proposed value | Status |
|---|---|---|
| Reason for request | BLOCKED pending Google's instruction | The public form has no Posts pilot / new-use-case-only option |
| Potential option | “Complete a compliance audit to request for additional quota” | Candidate only; a separate Post List Queries allocation is requested, but the form has no corresponding field |
| “Keep current quota / requested re-audit” | Do not select | No current re-audit request is recorded |

### Section 2 — Organization and Contact Information

| Form field | Proposed value | Status |
|---|---|---|
| Applicant type | Individual user | Candidate; VCM is a privately operated owner tool, not a registered organization in the available evidence |
| Full legal name | Fedor Milovanov | OWNER INPUT: confirm exact spelling as on the legal document |
| Organization legal name | `self` | If applying as an individual, the form explicitly instructs applicants to enter “self” |
| Parent company | `self` | If applying as an individual |
| Organization primary website | `https://github.com/FedorMilovanov/video-channel-manager` | Candidate; confirm Google accepts the public repository as the project page |
| Legal address — country | OWNER INPUT | Must be the real address jurisdiction, not current IP/VPN location |
| Legal address — street | OWNER INPUT | Required by form |
| City | OWNER INPUT | Required by form |
| State / Province | OWNER INPUT | Required by form |
| Postal code | OWNER INPUT | Required by form |
| Primary business category | OWNER INPUT | Select the truthful category matching the applicant's actual activity |
| Organization size/type | Independent Developer / Sole Proprietor | Candidate; confirm |
| Primary contact name | Fedor Milovanov | OWNER INPUT: confirm |
| Primary contact email | OWNER INPUT | Confirm the exact Google Account email used for Cloud Console and the existing approval correspondence. Do not copy a personal address into this public repository. |
| Technical contact | Same as primary contact | Candidate; confirm |
| Business contact | Same as primary contact | Candidate; confirm |

The current Privacy Policy already provides a GitHub issue/contact route for privacy questions and requests a private contact method. Confirm Google accepts that route. Do not publish a personal contact email unless the owner explicitly approves it.

### Section 3 — Business Model and Google Contacts

#### “Describe your organization's work as it relates to YouTube”

Draft (under the form's 5,000-character limit):

> Video Channel Manager is a privately operated, locally installed command-line application used by its owner for authorized YouTube channel administration and media organization. The proposed new capability is limited to read-only retrieval and display of Community posts from one exact owner-managed channel, The Legendary Poet (channel ID UC-78ys2S3cQ3lpqgXfo-SvQ). It will use the documented posts.list method to display only the source-returned post IDs, text, publication times, and publication/archive status in a local owner-only view. It will not compare API Data with local editorial records, calculate derived data, or generate discrepancy reports. It will not publish, edit, delete, schedule, or upload posts or images. It does not monitor third-party channels, sell data, serve advertisements, or provide public access to authorized post data.

#### Target audience

Candidate selections:
- Individual Content Creators (YouTubers, influencers)
- Internal Users

Do not select General Public, Enterprise Clients, Agencies, Researchers, or Media Companies unless the actual product/user base changes and the owner approves that representation.

#### Monetization

Candidate:
- Other: privately operated by the channel owner; no subscription, freemium tier, advertising, data brokerage, or sale of API data.

Confirm this reflects the actual business model. Do not imply that VCM is a public free SaaS.

#### Google representatives

- Candidate: “No, I do not have a Google representative.”
- Existing YouTube API Services correspondence exists, but no named account representative is recorded.
- Do not invent a representative name, email, or team.

#### “How did you first learn about the YouTube Data API?”

Candidate: official Google for Developers documentation. Confirm.

#### Content Owner ID / Google Ads Customer ID

Leave blank unless the owner actually manages the channel through YouTube Content Manager or has a relevant Google Ads Customer ID. Do not invent IDs.

### Section 4 — API Client Overview and Access Information

| Form field | Proposed value | Status |
|---|---|---|
| API Client Name | Video Channel Manager | CONFIRMED |
| Does the name contain “YouTube”? | No | CONFIRMED |
| Primary Access URL | `https://github.com/FedorMilovanov/video-channel-manager` | Candidate; local CLI has no hosted app URL |
| Privacy Policy URL | `https://github.com/FedorMilovanov/video-channel-manager/blob/main/PRIVACY.md` | CONFIRMED URL; update required before Posts feature is enabled |
| Terms URL | `https://github.com/FedorMilovanov/video-channel-manager/blob/main/TERMS.md` | CONFIRMED URL; review/update before enabling the feature |
| Is the API Client publicly accessible? | No | CONFIRMED as a private local CLI, subject to owner confirmation |
| Demo username/password | Leave blank | No public demo account is established; never create or disclose owner credentials for this request |
| Login URL | Not applicable | Local CLI |
| Special instructions | “Privately operated local CLI; see the public source repository and supporting screencast.” | Candidate wording |

The form says that an internal-only tool without a demo account should provide an end-to-end screencast. The existing VCM recording is useful baseline evidence, but it demonstrates the older metadata/subtitle workflow, **not** Posts API functionality. A Posts-specific end-to-end recording cannot be truthfully produced until Google grants access and the feature is implemented.

### Section 5 — Use Cases and Quota Extension Details

| Form field | Proposed value | Status |
|---|---|---|
| Number of project numbers | 1 | CONFIRMED |
| Project number | `1067074369047` | CONFIRMED from Google approval email |
| Project ID | `video-channel-manager` | Recorded in repository evidence; verify in Cloud Console |
| Use case category | “Other” — read-only creator-owned Community Posts inventory and source-data display | Candidate; ask Google which category they expect |
| Tools for Creators | Possible closest standard category | Candidate; not a perfect description of the current private CLI |
| Internal Company Tool | Do not select automatically | The tool is owner-operated; the form describes this category as proprietary tools for an organization's employees |
| OAuth 2.0 | Yes | CONFIRMED: VCM uses owner OAuth |
| Derived data / metrics / extended statistical storage | No | Not requested; no comparisons or derived outputs; initial `part` excludes `statistics` |
| Expected API volume | One unit per `posts.list` page; `maxResults=50`; total daily page count unknown until inventory | Do not invent a daily count |
| Existing ordinary quota | 110,000 shared units/day, approved for six months for the previous use case | CONFIRMED historical approval |
| Requested ordinary quota increase | None | Do not ask for a larger default shared quota in this proposal |
| Requested Posts quota | Separate Post List Queries allocation / pilot allowlisting | BLOCKED: current form has no field for it |

#### Exact detailed-justification text

Use only after Google confirms the correct intake route:

> This is a new, narrowly scoped use case for the existing Video Channel Manager API Client and Google Cloud project 1067074369047. We request pilot allowlisting for the documented read-only YouTube Data API method posts.list, limited to the owner-managed channel UC-78ys2S3cQ3lpqgXfo-SvQ (The Legendary Poet). The purpose is to retrieve and display the owner's own Community posts, including scheduled and archived posts visible to the owner, using only the source-returned post IDs, text, publication times, and status. The client will not compare API Data with local editorial records, create derived data or metrics, or generate discrepancy reports. It will not call posts.insert, posts.update, posts.delete, or posts.imageUpload. It will not request statistics, download audiovisual content, access third-party channels, or expose authorized data publicly. The method is documented as costing one unit per request against the separate Post List Queries quota. We are not requesting an increase to the project's existing ordinary 110,000-unit daily quota. Please confirm the pilot allowlisting procedure and the appropriate separate Post List Queries allocation for this use case.

### Section 6 — Evidence and Documentation

| Required / conditional item | Prepared evidence | Remaining work |
|---|---|---|
| Privacy Policy screenshots | Public `PRIVACY.md` and proposed Posts addendum | Capture current public page after owner approves contact route and policy text |
| Homepage screenshot with privacy link / YouTube branding | Public GitHub README has a “YouTube API Services — Video Channel Manager” heading and direct Privacy Policy / Terms / revocation links | Confirm Google accepts the repository landing page for a local CLI; capture a truthful screenshot |
| Terms of Service documentation | Public `TERMS.md` and proposed addendum | Owner review |
| OAuth flow screenshots | Existing owner OAuth workflow evidence | Need fresh consent/scope/revocation screenshots; do not expose tokens |
| Dashboard / feature screenshots | Not applicable as a hosted dashboard does not exist | Use the actual CLI/screencast; do not invent a dashboard |
| Architecture diagram | Mermaid flow in the application dossier | Export to an accepted image/PDF format if Google confirms the route |
| User-flow diagram | Same read-only flow | Export to an accepted image/PDF format if required |
| Other supporting materials | Existing VCM screencast and public source repository | A Posts-specific real end-to-end recording is pending pilot access and implementation |
| Installed-client remote update path | Not yet evidenced in the reviewed README | Verify/document a supported remote-update mechanism for this non-website CLI, or ask Google whether maintainer-driven GitHub updates satisfy the policy |

The public form currently describes file uploads as simulated and states that multiple uploads / files over 10 MB can cause submission errors. Verify the actual upload behavior before the final submission; do not assume that all evidence files were received.

### Section 7 — Attestations and Submission

The form requires every attestation to be selected, including:
- YouTube API Services Terms of Service;
- Google Privacy Policy;
- responsibility to track Developer Policy changes and notify YouTube of use-case changes;
- understanding that access may be terminated for non-compliance;
- accuracy and completeness of all information;
- consent to Google processing submission data, including automated/LLM-based processing;
- consent to support calls/chats being recorded;
- demo-account waiver if applicable.

**Owner only:** read each current statement and personally accept or decline it. No agent may tick these boxes, certify legal authority, or submit the form on the owner's behalf.

## C. Proposed separate pilot inquiry text

If Google directs us to a support/contact route rather than the generic quota form, use this concise request:

> We have an existing YouTube API Services-approved project, 1067074369047 (Video Channel Manager), with a 110,000-unit daily ordinary quota grant for its previously approved use case. We now want to request evaluation for the limited Posts API pilot, strictly read-only posts.list, for one exact owner-managed channel: The Legendary Poet, UC-78ys2S3cQ3lpqgXfo-SvQ. The official reference says Posts methods are limited to selected launch partners and posts.list uses a separate Post List Queries quota. The current public Audit and Quota Extension Form does not list posts.list or this separate bucket. Please advise the correct pilot enrollment / compliance route, eligibility criteria for a privately operated creator-owner tool, and how the separate Post List Queries allocation is requested. Please also advise whether a locally installed owner-operated CLI maintained through its GitHub repository satisfies the Developer Policy requirement that non-website API Clients be capable of remote updates. We are not asking to increase the existing ordinary quota.

## D. Final pre-submit checklist

- [ ] Google confirms the correct pilot intake route.
- [ ] Google confirms whether a private owner-only CLI is eligible.
- [ ] A supported remote-update mechanism for the installed CLI is documented and verified, or Google confirms that the actual maintainer-driven update path is sufficient.
- [ ] Exact legal applicant name confirmed.
- [ ] Legal address supplied by the owner.
- [ ] Console account and primary contact email confirmed.
- [ ] Project ID and project number rechecked in Cloud Console.
- [ ] Public privacy contact route approved.
- [ ] Privacy / Terms changes reviewed by owner.
- [ ] Correct quota wording confirmed; no false 10k or 110k request.
- [ ] Evidence files meet current upload requirements.
- [ ] Owner personally accepts all legal attestations.
- [ ] Owner explicitly authorizes final submission.

**Current disposition:** do not reply to the approval email and do not submit the form yet. First confirm how the API Quota Request Form should represent the new Posts pilot and separate quota. The missing legal owner inputs are genuine blockers, not clerical omissions.
