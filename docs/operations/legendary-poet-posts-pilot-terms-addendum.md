# Draft Terms Addendum — YouTube Posts API Pilot

**Status:** DRAFT · NOT YET EFFECTIVE · POSTS API NOT ENABLED  
**Prepared:** 1 December 2026  
**Applies to:** Video Channel Manager (VCM), project `legendary-poet`, exact YouTube channel `UC-78ys2S3cQ3lpqgXfo-SvQ`

This text is proposed language for a future update to the public [Video Channel Manager Terms of Use](../../TERMS.md). It does not activate the Posts API or create permission to access it.

## Proposed section: YouTube Community Posts — read-only pilot

If Google expressly approves the VCM Google Cloud project for the YouTube Posts API pilot, and the channel owner separately enables the feature after reviewing the updated Privacy Policy, VCM may use the official `posts.list` method to retrieve Community posts belonging only to the owner's exact The Legendary Poet channel (`UC-78ys2S3cQ3lpqgXfo-SvQ`).

The proposed feature is strictly read-only. It is intended to display the owner's own Community posts and the source-returned IDs, text, publication times, and publication/archive status in a local owner-only view. It will not compare API Data with local editorial records or create new or derived data or metrics.

The feature does not authorize VCM to:
- create or publish a Community post;
- edit, archive, or delete a post;
- upload, add, replace, or remove post images;
- access non-public data for any channel other than the exact owner-authorized channel;
- expose owner-authorized post data to the public or unrelated third parties.

Any future write capability or broader channel scope requires a separate explicit owner decision, updated disclosures, and any prior Google approval required by the YouTube API Services Terms and Developer Policies.

## Pilot availability

The Posts API is documented as a limited pilot for selected launch partners / approved Google Cloud projects. VCM must not call any Posts API method until Google has explicitly confirmed that the relevant project is allowlisted and the required separate Post List Queries quota is available.

The existing VCM ordinary YouTube Data API quota approval does not imply Posts API access or approval of this new use case.

## No change to YouTube content

The read-only pilot does not modify content or visibility settings on YouTube. The owner remains responsible for all editorial, rights, and publication decisions. Displaying the source-returned fields does not constitute a publication instruction.

## Publication gate

This addendum may be merged into the public Terms only after the owner approves the wording and the actual implementation matches it. It must not be interpreted as legal acceptance by the owner or as authorization to submit a Google form on the owner's behalf.
