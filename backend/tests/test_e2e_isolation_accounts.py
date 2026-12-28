"""The deployed isolation accounts Terraform and the seeder write sign in and hold what the e2e reads.

`infra/e2e_isolation.tf` writes each account's sign-in into a write-only SSM parameter, and
`e2e.seed_isolation` writes each account's user, monitor and counter rows from the shared
fixture, because registration is closed and the e2e only reads, then sets each password
credential from SSM. These tests write the rows and the credential through the seeder and
drive the app as the deployed stage would: sign in, read the token's tenant, list the
monitor. A change to the stored shape of a user, a credential or a monitor that the seeder
misses fails here, not on a deployed stage.
"""

from __future__ import annotations

import json
import re
import secrets
from typing import TYPE_CHECKING, Final

import boto3
import pytest
from webbpulse.e2e.identity import decode_claims
from webbpulse.identity.api_keys import TENANT_CLAIM
from webbpulse.identity.glue import create_identity_tables
from webbpulse.tenancy.core import parse_org_id

from app.domains.checks.models import CheckConfig
from app.domains.identity.users import WatchlampUser
from app.domains.monitors.models import Monitor
from app.domains.monitors.repository import _to_item, monitor_repository
from app.settings import get_settings
from e2e.isolation_rows import (
    MONITOR_ATTRIBUTES,
    USER_ATTRIBUTES,
    IsolationTenant,
    load_fixture,
    monitor_counter_item,
    monitor_item,
    user_item,
)
from e2e.seed_isolation import put_if_absent, seed_account
from scripts.export_openapi import BACKEND_DIR
from tests.domains.monitors.conftest import auth_headers

if TYPE_CHECKING:
    from fastapi.testclient import TestClient
    from mypy_boto3_dynamodb.service_resource import DynamoDBServiceResource, Table

FIXTURE: Final = load_fixture()
TENANTS: Final = FIXTURE.tenants
EMAIL_DOMAIN: Final = "staging.watchlamp.dev"
PASSWORD: Final = secrets.token_urlsafe(30)
PARAMETER_PREFIX: Final = "/watchlamp-test/e2e/isolation"


def email_of(tenant: IsolationTenant) -> str:
    """Return the staging email Terraform gives an account.

    Args:
        tenant: The account.

    Returns:
        The email.
    """
    return f"isolation-{tenant.name}@{EMAIL_DOMAIN}"


@pytest.fixture
def identity_tables(dynamodb_resource: DynamoDBServiceResource) -> None:
    """Create the identity tables, the users table included, in the mocked account.

    Args:
        dynamodb_resource: The mocked DynamoDB service resource.
    """
    create_identity_tables(dynamodb_resource.meta.client, get_settings().dynamodb_table_prefix)


def put_account(tenant: IsolationTenant) -> None:
    """Write one account's user row and seed its password, as the e2e seeder does.

    Args:
        tenant: The account.
    """
    prefix = get_settings().dynamodb_table_prefix
    users = boto3.resource("dynamodb").Table(f"{prefix}-users")
    assert put_if_absent(users, user_item(FIXTURE, tenant, email_of(tenant)), "id") == "written"
    ssm = boto3.client("ssm")
    parameter = f"{PARAMETER_PREFIX}/{tenant.name}"
    value = json.dumps({"email": email_of(tenant), "password": PASSWORD, "user_id": tenant.user_id})
    ssm.put_parameter(Name=parameter, Type="SecureString", Value=value)
    credentials = boto3.resource("dynamodb").Table(f"{prefix}-credentials")
    assert seed_account(ssm, credentials, parameter) == "written"


@pytest.mark.parametrize("name", sorted(TENANTS))
def test_an_account_signs_in_bound_to_its_org(client: TestClient, identity_tables: None, name: str) -> None:
    _ = identity_tables
    tenant = TENANTS[name]
    put_account(tenant)

    response = client.post("/api/auth/login", json={"email": email_of(tenant), "password": PASSWORD})

    assert response.status_code == 200, response.text
    _, claims = decode_claims(response.json()["access_token"])
    assert claims[TENANT_CLAIM] == tenant.org_id


def test_a_wrong_password_is_refused(client: TestClient, identity_tables: None) -> None:
    _ = identity_tables
    tenant = TENANTS["tenant-a"]
    put_account(tenant)

    response = client.post("/api/auth/login", json={"email": email_of(tenant), "password": PASSWORD + "x"})

    assert response.status_code == 401


def test_each_account_has_its_own_org() -> None:
    orgs = [parse_org_id(tenant.org_id) for tenant in TENANTS.values()]

    assert sorted(TENANTS) == ["tenant-a", "tenant-b"]
    assert len(set(orgs)) == len(orgs)


@pytest.mark.parametrize("name", sorted(TENANTS))
def test_the_monitor_row_is_what_the_repository_writes(name: str) -> None:
    tenant = TENANTS[name]
    monitor = Monitor(
        monitor_id=tenant.monitor_id,
        org_id=tenant.org_id,
        name=f"Isolation probe {name}",
        type="http",
        check=CheckConfig.model_validate_json(FIXTURE.check_json),
        interval_s=300,
        threshold=2,
        state="paused",
        consecutive_failures=0,
        shard_id=None,
        paused=True,
        version=1,
        created_at=FIXTURE.created_at,
        updated_at=FIXTURE.created_at,
    )

    assert monitor_item(FIXTURE, tenant) == _to_item(monitor, {})


@pytest.mark.parametrize("name", sorted(TENANTS))
def test_an_account_lists_its_monitor_and_counts_it(client: TestClient, table: Table, name: str) -> None:
    tenant = TENANTS[name]
    table.put_item(Item=monitor_item(FIXTURE, tenant))
    table.put_item(Item=monitor_counter_item(tenant))

    response = client.get("/v1/monitors", headers=auth_headers(tenant.org_id))

    assert response.status_code == 200, response.text
    listed = [monitor["monitor_id"] for monitor in response.json()["items"]]
    assert listed == [tenant.monitor_id]
    assert monitor_repository(get_settings()).monitor_count(tenant.org_id) == 1


def granted_attributes(sid: str) -> list[str]:
    """Read the attribute list one isolation seed statement in `infra/e2e_isolation.tf` allows.

    Args:
        sid: The statement's sid.

    Returns:
        The attribute names, in order.
    """
    source = (BACKEND_DIR.parent / "infra" / "e2e_isolation.tf").read_text(encoding="utf-8")
    match = re.search(rf'sid\s*=\s*"{sid}".*?"dynamodb:Attributes"\s*=\s*\[([^\]]*)\]', source, re.DOTALL)
    assert match, sid
    return re.findall(r'"([^"]+)"', match.group(1))


def test_the_seed_grants_allow_exactly_the_attributes_the_rows_carry() -> None:
    tenant = TENANTS["tenant-a"]
    main_attributes = {*monitor_item(FIXTURE, tenant), *monitor_counter_item(tenant)}

    assert granted_attributes("E2ESeedIsolationUsers") == list(USER_ATTRIBUTES)
    assert granted_attributes("E2ESeedIsolationMonitors") == list(MONITOR_ATTRIBUTES)
    assert set(user_item(FIXTURE, tenant, email_of(tenant))) == set(USER_ATTRIBUTES)
    assert main_attributes == set(MONITOR_ATTRIBUTES)


def test_the_seed_can_not_make_an_account_a_product_admin() -> None:
    assert "is_admin" not in granted_attributes("E2ESeedIsolationUsers")
    assert "is_admin" not in user_item(FIXTURE, TENANTS["tenant-a"], email_of(TENANTS["tenant-a"]))


def test_a_seeded_user_row_loads_as_a_non_admin() -> None:
    tenant = TENANTS["tenant-a"]

    user = WatchlampUser.model_validate(user_item(FIXTURE, tenant, email_of(tenant)))

    assert user.is_admin is False
