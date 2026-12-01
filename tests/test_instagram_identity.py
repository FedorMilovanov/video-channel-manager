from __future__ import annotations

from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from video_channel_manager.exchange.instagram_identity import (
    InstagramAccountObservation,
    InstagramProjectBinding,
    InstagramProjectBindingRegistry,
)


ACCOUNT_DIGEST = "sha256:" + "a" * 64
SCOPE_DIGEST = "sha256:" + "b" * 64
NOW = datetime(2026, 8, 20, 0, 30, tzinfo=UTC)


def _instagram_login_observation(*, account_id: str = "123456789012345", username: str = "TheLegendaryPoOet"):
    return InstagramAccountObservation(
        login_mode="instagram_login",
        provider_host="graph.instagram.com",
        api_version="v23.0",
        instagram_professional_account_id=account_id,
        username_observed=username,
        account_type_observed="CREATOR",
        facebook_page_id=None,
        granted_scopes=("instagram_business_basic",),
        observed_at=NOW,
        account_evidence_sha256=ACCOUNT_DIGEST,
        scope_evidence_sha256=SCOPE_DIGEST,
    )


def test_instagram_login_identity_proof_does_not_require_facebook_page_or_publish_scope() -> None:
    observation = _instagram_login_observation()

    assert observation.instagram_professional_account_id == "123456789012345"
    assert observation.facebook_page_id is None
    assert observation.granted_scopes == ("instagram_business_basic",)
    assert observation.account_evidence_sha256 == ACCOUNT_DIGEST
    assert observation.scope_evidence_sha256 == SCOPE_DIGEST
    assert observation.provider_writes_authorized is False


def test_identity_observation_requires_distinct_account_and_scope_evidence() -> None:
    with pytest.raises(ValidationError, match="distinct provider-read artifacts"):
        InstagramAccountObservation(
            login_mode="instagram_login",
            provider_host="graph.instagram.com",
            api_version="v23.0",
            instagram_professional_account_id="123456789012345",
            granted_scopes=("instagram_business_basic",),
            observed_at=NOW,
            account_evidence_sha256=ACCOUNT_DIGEST,
            scope_evidence_sha256=ACCOUNT_DIGEST,
        )


def test_instagram_login_rejects_wrong_host_or_missing_basic_scope() -> None:
    with pytest.raises(ValidationError, match=r"graph\.instagram\.com"):
        InstagramAccountObservation(
            login_mode="instagram_login",
            provider_host="graph.facebook.com",
            api_version="v23.0",
            instagram_professional_account_id="123456789012345",
            granted_scopes=("instagram_business_basic",),
            observed_at=NOW,
            account_evidence_sha256=ACCOUNT_DIGEST,
            scope_evidence_sha256=SCOPE_DIGEST,
        )

    with pytest.raises(ValidationError, match="instagram_business_basic"):
        InstagramAccountObservation(
            login_mode="instagram_login",
            provider_host="graph.instagram.com",
            api_version="v23.0",
            instagram_professional_account_id="123456789012345",
            granted_scopes=("instagram_business_content_publish",),
            observed_at=NOW,
            account_evidence_sha256=ACCOUNT_DIGEST,
            scope_evidence_sha256=SCOPE_DIGEST,
        )


def test_facebook_login_identity_proof_requires_linked_page_and_page_discovery_scope() -> None:
    observation = InstagramAccountObservation(
        login_mode="facebook_login",
        provider_host="graph.facebook.com",
        api_version="v23.0",
        instagram_professional_account_id="987654321098765",
        username_observed="lordgodstrength",
        account_type_observed="CREATOR",
        facebook_page_id="112233445566778",
        granted_scopes=("instagram_basic", "pages_show_list"),
        observed_at=NOW,
        account_evidence_sha256=ACCOUNT_DIGEST,
        scope_evidence_sha256=SCOPE_DIGEST,
    )

    assert observation.facebook_page_id == "112233445566778"

    with pytest.raises(ValidationError, match="linked Facebook Page ID"):
        InstagramAccountObservation(
            login_mode="facebook_login",
            provider_host="graph.facebook.com",
            api_version="v23.0",
            instagram_professional_account_id="987654321098765",
            facebook_page_id=None,
            granted_scopes=("instagram_basic", "pages_show_list"),
            observed_at=NOW,
            account_evidence_sha256=ACCOUNT_DIGEST,
            scope_evidence_sha256=SCOPE_DIGEST,
        )


def test_registry_rejects_cross_project_provider_reuse() -> None:
    def binding(project_key: str) -> InstagramProjectBinding:
        return InstagramProjectBinding(
            project_key=project_key,
            instagram_professional_account_id="123456789012345",
            observation_sha256=ACCOUNT_DIGEST,
            username_observed="TheLegendaryPoOet",
            approved_at=NOW,
            approved_by="reviewer",
        )

    first = binding("legendary-poet")
    assert first.provider_writes_authorized is False
    with pytest.raises(ValidationError, match="cannot bind to multiple projects"):
        InstagramProjectBindingRegistry(bindings=(first, binding("lord-god-strength")))
