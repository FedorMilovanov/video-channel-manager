# Draft Privacy Policy Addendum — YouTube Posts API Pilot

**Status:** DRAFT · NOT YET EFFECTIVE · POSTS API NOT ENABLED  
**Prepared:** 1 December 2026  
**Applies to:** Video Channel Manager (VCM), project `legendary-poet`, exact YouTube channel `UC-78ys2S3cQ3lpqgXfo-SvQ`

This text is proposed language for a future update to the public [Video Channel Manager Privacy Policy](../../PRIVACY.md). It is not a statement that VCM currently accesses YouTube Posts API data. No Posts API request has been made, and this feature must remain disabled until Google explicitly approves the project for the pilot and the owner accepts the updated policy.

## Proposed section: YouTube Community Posts (read-only pilot)

If Google approves the YouTube Posts API pilot and the owner explicitly enables the feature, Video Channel Manager will use only the documented read-only `posts.list` method to retrieve Community posts belonging to the exact owner-managed channel **The Legendary Poet** (`UC-78ys2S3cQ3lpqgXfo-SvQ`).

The feature is intended to display the owner's current YouTube Community post inventory in a local owner-only view. It does not compare API Data with local editorial records or create derived reports. It may retrieve:
- YouTube post IDs;
- the channel ID associated with each post;
- post text;
- publication timestamps;
- processing, publishing, and archive status.

The initial implementation will request only the `id`, `snippet`, and `status` parts. It will not request post statistics or image attachment metadata. It will not download, copy, cache, or redistribute post images, videos, or other audiovisual content.

The owner-authorized request may return scheduled or archived posts that are visible only to the channel owner. Such information is Authorized Data. It is processed locally solely to display the source-returned fields to the authorizing owner; it is not compared with other sources, converted into derived data, made public, or shared with unrelated third parties. Access is limited to the authorizing owner and agents expressly approved by that owner.

The Posts pilot feature will not:
- create, publish, schedule, edit, archive, or delete posts;
- upload or replace post images;
- access third-party channels or other content owners' non-public data;
- use post data for advertising, viewer profiling, data brokerage, or model training;
- request or calculate post statistics or derived metrics.

## Storage and retention

Post text, identifiers, timestamps, and status returned by `posts.list` will be stored only as needed for the owner's current viewing task. The VCM implementation must refresh or delete this non-statistical API Data within 30 calendar days. It must not preserve a permanent copy of the YouTube API response, compare it with local editorial records, or create derived data from it.

No API Data from this feature will be sent to a third-party analytics, advertising, or data-broker service. The initial proposed implementation is local-only, apart from requests to and responses from Google's official YouTube API infrastructure.

## Deletion and revocation

The owner may request deletion of locally stored API Data through the VCM privacy contact route. Such requests must be handled as soon as possible and within the applicable YouTube policy deadline, including seven calendar days for user-requested deletion.

The owner may revoke VCM's Google authorization through [Google Account third-party access settings](https://security.google.com/settings/security/permissions). VCM must respect revocation, stop further access, revoke the token through the supported authorization flow where applicable, and delete the associated Authorized Data within the applicable policy deadline.

Deleting local VCM data does not delete the original post or any other content stored by YouTube. To change or delete a post on YouTube, the owner must use YouTube or an authorized client that supports that action. The proposed VCM Posts pilot does not support such changes.

## User notice and consent

Before the Posts feature is enabled, VCM must:
1. publish this updated Privacy Policy;
2. present the updated policy to the authorizing user and require acceptance before the feature can access Posts API data;
3. clearly identify the exact channel being accessed;
4. explain that the feature is read-only and does not publish or modify posts;
5. provide a clear, straightforward way to request deletion of locally stored data.

The existing VCM CLI does not currently have a verified Posts-specific privacy-acceptance or deletion control. These controls must be implemented or otherwise provided and verified before pilot activation. A link in the README alone must not be treated as proof that an in-product acceptance flow exists.

## Contact information — owner action required

The existing policy points privacy questions to the repository issue/contact page and asks the requester to obtain a private contact method. This is the current contact route. Before submission, confirm that Google accepts it; the owner may optionally approve a dedicated public contact address, but it is not added automatically.

**Optional owner-approved public contact address (leave the existing GitHub private-contact route in place unless the owner chooses otherwise):**

`[OPTIONAL — ADD ONLY IF THE OWNER EXPLICITLY APPROVES PUBLICATION]`

## Publication gate

This addendum may be merged into the public Privacy Policy only after:
- the owner approves the exact wording and public contact route;
- Google confirms the pilot application route;
- the feature's actual storage, refresh, deletion, and consent controls match the statements above.

If the final implementation requests `attachments`, `statistics`, additional scopes, other channels, or any write method, this text is no longer sufficient and must be reviewed again before that use.
