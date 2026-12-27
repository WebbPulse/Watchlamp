"""The staging isolation accounts Terraform writes sign in and hold what the e2e reads.

`infra/e2e_isolation.tf` writes each account's rows straight into the tables from the
templates under `infra/templates/`, because registration is closed and the e2e only reads.
These tests render the same templates the way Terraform's `templatefile` does, load the rows
into the mocked tables, and drive the app as the deployed stage would: sign in, read the
token's tenant, list the monitor. A change to the stored shape of a user, a credential or a
monitor that the templates miss fails here, not on the staging run.
"""

from __future__ import annotations

import json
import secrets
from string import Template
from typing import TYPE_CHECKING, Any, Final

import bcrypt
import boto3
import pytest
from boto3.dynamodb.types import TypeDeserializer
from webbpulse.e2e.identity import decode_claims
from webbpulse.identity.api_keys import TENANT_CLAIM
from webbpulse.identity.glue import create_identity_tables
from webbpulse.tenancy.core import parse_org_id

from app.domains.checks.models import CheckConfig
from app.domains.monitors.models import Monitor
from app.domains.monitors.repository import _to_item, monitor_repository
from app.settings import get_settings
from scripts.export_openapi import BACKEND_DIR
from tests.domains.monitors.conftest import auth_headers

if TYPE_CHECKING:
    from fastapi.testclient import TestClient
    from mypy_boto3_dynamodb.service_resource import DynamoDBServiceResource, Table

TEMPLATES_DIR: Final = BACKEND_DIR.parent / "infra" / "templates"
FIXTURE: Final[dict[str, Any]] = json.loads((TEMPLATES_DIR / "e2e_isolation.json").read_text())
TENANTS: Final[dict[str, dict[str, str]]] = FIXTURE["tenants"]
CREATED_AT: Final[str] = FIXTURE["created_at"]
CHECK_JSON: Final[str] = FIXTURE["check_json"]
EMAIL_DOMAIN: Final = "staging.watchlamp.dev"
PASSWORD: Final = secrets.token_urlsafe(30)
TERRAFORM_BCRYPT_COST: Final = 10


def render(template: str, **values: str) -> dict[str, Any]:
    """Render one of the item templates as `templatefile` would and parse the item.

    Args:
        template: The template's file name under `infra/templates/`.
        values: The template variables.

    Returns:
        The item in DynamoDB's attribute-value JSON.
    """
    text = (TEMPLATES_DIR / template).read_text()
    return json.loads(Template(text).substitute(values))


def plain(item: dict[str, Any]) -> dict[str, Any]:
    """Convert an attribute-value item to plain Python values.

    Args:
        item: The item in DynamoDB's attribute-value JSON.

    Returns:
        The item as boto3's resource layer reads it.
    """
    deserializer = TypeDeserializer()
    return {name: deserializer.deserialize(value) for name, value in item.items()}


def terraform_hash(password: str) -> str:
    """Hash a password the way the random provider's `bcrypt_hash` does.

    Args:
        password: The password.

    Returns:
        A `$2a$` hash at the provider's cost.
    """
    hashed = bcrypt.hashpw(password.encode(), bcrypt.gensalt(rounds=TERRAFORM_BCRYPT_COST)).decode()
    return "$2a$" + hashed.removeprefix("$2b$")


def email_of(tenant: dict[str, str]) -> str:
    """Return the staging email Terraform gives an account.

    Args:
        tenant: The account's fixture entry.

    Returns:
        The email.
    """
    return f"{tenant['email_local_part']}@{EMAIL_DOMAIN}"


@pytest.fixture
def identity_tables(dynamodb_resource: DynamoDBServiceResource) -> None:
    """Create the identity tables, the users table included, in the mocked account.

    Args:
        dynamodb_resource: The mocked DynamoDB service resource.
    """
    create_identity_tables(dynamodb_resource.meta.client, get_settings().dynamodb_table_prefix)


def put_account(name: str, tenant: dict[str, str]) -> None:
    """Write one account's user and password rows, as Terraform does.

    Args:
        name: The account's key, `tenant-a` or `tenant-b`.
        tenant: The account's fixture entry.
    """
    prefix = get_settings().dynamodb_table_prefix
    dynamodb = boto3.client("dynamodb")
    user = render(
        "e2e_isolation_user.json.tftpl",
        user_id=tenant["user_id"],
        email=email_of(tenant),
        org_id=tenant["org_id"],
        display_name=f"Watchlamp isolation {name}",
        created_at=CREATED_AT,
    )
    credential = render(
        "e2e_isolation_credential.json.tftpl",
        user_id=tenant["user_id"],
        password_hash=terraform_hash(PASSWORD),
        created_at=CREATED_AT,
    )
    dynamodb.put_item(TableName=f"{prefix}-users", Item=user)
    dynamodb.put_item(TableName=f"{prefix}-credentials", Item=credential)


def monitor_item(name: str, tenant: dict[str, str]) -> dict[str, Any]:
    """Render one account's monitor row.

    Args:
        name: The account's key.
        tenant: The account's fixture entry.

    Returns:
        The item in DynamoDB's attribute-value JSON.
    """
    return render(
        "e2e_isolation_monitor.json.tftpl",
        org_id=tenant["org_id"],
        monitor_id=tenant["monitor_id"],
        name=f"Isolation probe {name}",
        created_at=CREATED_AT,
        check_json=json.dumps(CHECK_JSON),
    )


@pytest.mark.parametrize("name", sorted(TENANTS))
def test_an_account_signs_in_bound_to_its_org(client: TestClient, identity_tables: None, name: str) -> None:
    _ = identity_tables
    tenant = TENANTS[name]
    put_account(name, tenant)

    response = client.post("/api/auth/login", json={"email": email_of(tenant), "password": PASSWORD})

    assert response.status_code == 200, response.text
    _, claims = decode_claims(response.json()["access_token"])
    assert claims[TENANT_CLAIM] == tenant["org_id"]


def test_a_wrong_password_is_refused(client: TestClient, identity_tables: None) -> None:
    _ = identity_tables
    tenant = TENANTS["tenant-a"]
    put_account("tenant-a", tenant)

    response = client.post("/api/auth/login", json={"email": email_of(tenant), "password": PASSWORD + "x"})

    assert response.status_code == 401


def test_each_account_has_its_own_org() -> None:
    orgs = [parse_org_id(tenant["org_id"]) for tenant in TENANTS.values()]

    assert sorted(TENANTS) == ["tenant-a", "tenant-b"]
    assert len(set(orgs)) == len(orgs)


@pytest.mark.parametrize("name", sorted(TENANTS))
def test_the_monitor_row_is_what_the_repository_writes(name: str) -> None:
    tenant = TENANTS[name]
    monitor = Monitor(
        monitor_id=tenant["monitor_id"],
        org_id=tenant["org_id"],
        name=f"Isolation probe {name}",
        type="http",
        check=CheckConfig.model_validate_json(CHECK_JSON),
        interval_s=300,
        threshold=2,
        state="paused",
        consecutive_failures=0,
        shard_id=None,
        paused=True,
        version=1,
        created_at=CREATED_AT,
        updated_at=CREATED_AT,
    )

    assert plain(monitor_item(name, tenant)) == _to_item(monitor, {})


@pytest.mark.parametrize("name", sorted(TENANTS))
def test_an_account_lists_its_monitor_and_counts_it(client: TestClient, table: Table, name: str) -> None:
    tenant = TENANTS[name]
    table.put_item(Item=plain(monitor_item(name, tenant)))
    table.put_item(Item=plain(render("e2e_isolation_monitor_counter.json.tftpl", org_id=tenant["org_id"])))

    response = client.get("/v1/monitors", headers=auth_headers(tenant["org_id"]))

    assert response.status_code == 200, response.text
    listed = [monitor["monitor_id"] for monitor in response.json()["items"]]
    assert listed == [tenant["monitor_id"]]
    assert monitor_repository(get_settings()).monitor_count(tenant["org_id"]) == 1
