"""The identity domain: discovery, signing keys and the org claim on every token."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from webbpulse.identity import E2E_USER_ATTRIBUTE, ConfirmationFailed, LoginRejected
from webbpulse.identity.api_keys import TENANT_CLAIM
from webbpulse.identity.users import USERS_TABLE_SPEC
from webbpulse.tenancy.core import parse_org_id
from webbpulse.testing import create_table

from app.domains.identity.addresses import is_reserved_address
from app.domains.identity.hooks import WatchlampIdentityHooks
from app.domains.identity.router import LOCAL_AUDIENCE, LOCAL_ISSUER, build_identity_settings
from app.domains.identity.users import WatchlampUser
from app.settings import get_settings

if TYPE_CHECKING:
    from fastapi.testclient import TestClient
    from mypy_boto3_dynamodb.service_resource import DynamoDBServiceResource

PREFIX = "watchlamp-test"


@pytest.fixture
def hooks(dynamodb_resource: DynamoDBServiceResource) -> WatchlampIdentityHooks:
    """Build the hooks over a mocked users table.

    Args:
        dynamodb_resource: The mocked DynamoDB service resource.

    Returns:
        The hooks under test.
    """
    request = USERS_TABLE_SPEC.create_table_request(PREFIX)
    create_table(dynamodb_resource, request["TableName"], request=dict(request))
    return WatchlampIdentityHooks(model=WatchlampUser, prefix=PREFIX)


def test_discovery_names_the_local_issuer(client: TestClient) -> None:
    response = client.get("/api/auth/.well-known/openid-configuration")

    assert response.status_code == 200
    body = response.json()
    assert body["issuer"] == LOCAL_ISSUER
    assert body["jwks_uri"] == f"{LOCAL_ISSUER}/.well-known/jwks.json"


def test_jwks_serves_a_signing_key(client: TestClient) -> None:
    response = client.get("/api/auth/.well-known/jwks.json")

    assert response.status_code == 200
    keys = response.json()["keys"]
    assert len(keys) == 1
    assert keys[0]["alg"] == "RS256"


def test_registration_is_closed(client: TestClient) -> None:
    response = client.post("/api/auth/register", json={"email": "a@example.com", "password": "x" * 16})

    assert response.status_code in {403, 404}


def test_local_settings_sign_in_process() -> None:
    settings = build_identity_settings(get_settings())

    assert settings.issuer == LOCAL_ISSUER
    assert settings.audience == LOCAL_AUDIENCE
    assert settings.signer == "local"
    assert not settings.registration_enabled
    assert not settings.totp_enabled
    assert not settings.passkeys_enabled


def test_configured_issuer_overrides_the_local_default(monkeypatch: pytest.MonkeyPatch) -> None:
    issuer = "https://api.staging.watchlamp.dev/api/auth"
    monkeypatch.setenv("IDENTITY_ISSUER", issuer)
    monkeypatch.setenv("IDENTITY_AUDIENCE", "watchlamp-staging-api")
    monkeypatch.setenv("IDENTITY_SIGNING_KEY_ARNS", '["arn:aws:kms:us-west-2:1:key/abc"]')

    settings = build_identity_settings(get_settings())

    assert settings.issuer == issuer
    assert settings.audience == "watchlamp-staging-api"
    assert settings.signer == "kms"
    assert not settings.registration_enabled


def test_new_account_gets_an_org_of_its_own(hooks: WatchlampIdentityHooks) -> None:
    first = hooks.create_user(email="a@example.com", attributes={})
    second = hooks.create_user(email="b@example.com", attributes={})

    assert first["org_id"]
    assert second["org_id"]
    assert first["org_id"] != second["org_id"]


def test_new_account_org_id_is_one_the_tenancy_layer_accepts(hooks: WatchlampIdentityHooks) -> None:
    org_id = hooks.create_user(email="a@example.com", attributes={})["org_id"]

    assert parse_org_id(org_id) == org_id


def test_account_with_a_uuid_org_keeps_it(
    hooks: WatchlampIdentityHooks, dynamodb_resource: DynamoDBServiceResource
) -> None:
    user_id = str(hooks.create_user(email="a@example.com", attributes={})["id"])
    uuid_org = "3f0c1f5e-8a55-4c39-9d5b-0f5a2f3f7c11"
    dynamodb_resource.Table(USERS_TABLE_SPEC.table_name(PREFIX)).update_item(
        Key={"id": user_id},
        UpdateExpression="SET org_id = :org",
        ExpressionAttributeValues={":org": uuid_org},
    )

    loaded = hooks.load_user_by_id(user_id) or {}

    assert loaded["org_id"] == uuid_org
    assert hooks.claims_for(loaded) == {TENANT_CLAIM: uuid_org}


def test_registration_cannot_choose_an_org(hooks: WatchlampIdentityHooks) -> None:
    user = hooks.create_user(email="a@example.com", attributes={"org_id": "someone-elses-org"})

    assert user["org_id"] != "someone-elses-org"


def test_claims_carry_the_org_as_tenant(hooks: WatchlampIdentityHooks) -> None:
    user = hooks.create_user(email="a@example.com", attributes={})

    claims = hooks.claims_for(hooks.load_user_by_id(str(user["id"])) or {})

    assert claims == {TENANT_CLAIM: user["org_id"]}


def test_claims_are_empty_for_a_row_without_an_org(hooks: WatchlampIdentityHooks) -> None:
    assert hooks.claims_for({"id": "u1", "email": "a@example.com"}) == {}


@pytest.mark.parametrize(
    ("email", "reserved"),
    [
        ("a@isolation.invalid", True),
        (" A@Isolation.INVALID. ", True),
        ("a@mail.test", True),
        ("a@mail.example", True),
        ("a@localhost", True),
        ("a@example.com", False),
        ("a@invalid.com", False),
        ("invalid@contest", False),
        ("", False),
    ],
)
def test_reserved_addresses_are_told_by_their_top_level_domain(email: str, reserved: bool) -> None:  # noqa: FBT001
    assert is_reserved_address(email) is reserved


def test_no_provider_sign_up_can_take_a_reserved_address(hooks: WatchlampIdentityHooks) -> None:
    with pytest.raises(LoginRejected) as refusal:
        hooks.create_user(email="a@isolation.invalid", attributes={"email_verified": True, "name": "A"})

    assert refusal.value.error_code == "EMAIL_VERIFICATION_REQUIRED"
    assert hooks.load_user_by_email("a@isolation.invalid") is None


def test_the_package_can_still_create_its_ephemeral_e2e_users(hooks: WatchlampIdentityHooks) -> None:
    marked = {E2E_USER_ATTRIBUTE: True}

    assert hooks.create_user(email="e2e-run1@e2e.invalid", attributes=marked)["org_id"]
    with pytest.raises(LoginRejected):
        hooks.create_user(email="isolation-tenant-a@isolation.invalid", attributes=marked)


def test_an_account_cannot_move_to_a_reserved_address(hooks: WatchlampIdentityHooks) -> None:
    user_id = str(hooks.create_user(email="a@example.com", attributes={})["id"])

    with pytest.raises(ConfirmationFailed):
        hooks.change_email(user_id, "a@isolation.invalid")
    assert (hooks.load_user_by_id(user_id) or {})["email"] == "a@example.com"

    hooks.change_email(user_id, "b@example.com")
    assert (hooks.load_user_by_id(user_id) or {})["email"] == "b@example.com"
