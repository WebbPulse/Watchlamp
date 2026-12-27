"""The isolation seeder writes each account's rows and password credential, once, and silently.

`e2e.seed_isolation` runs before the staging suite under the e2e role. It must write a
verifying bcrypt row when there is none or the stored one is stale, leave a current row
alone, write each account's user, monitor and counter rows only when absent, do nothing when
the workflow names no accounts, and never print a password or hash.
"""

from __future__ import annotations

import json
import logging
import secrets
from typing import TYPE_CHECKING, Final

import boto3
import pytest
from botocore.exceptions import ClientError
from webbpulse.identity.glue import create_identity_tables
from webbpulse.security import hash_password, verify_password

from app.settings import get_settings
from e2e.isolation_rows import IsolationFixture, IsolationTenant, monitor_counter_item, monitor_item, user_item
from e2e.isolation_tenants import PREFIX_VARIABLE, TENANT_PARAMETERS
from e2e.seed_isolation import (
    MAIN_TABLE_VARIABLE,
    PASSWORD_CREDENTIAL,
    TABLE_VARIABLE,
    USERS_TABLE_VARIABLE,
    main,
    put_if_absent,
    seed,
    seed_account,
    seed_rows,
)

if TYPE_CHECKING:
    from collections.abc import Mapping

    from mypy_boto3_dynamodb.service_resource import DynamoDBServiceResource, Table

    from e2e.isolation_tenants import SsmReader

PREFIX: Final = "/watchlamp-test/e2e/isolation"
PASSWORDS: Final = {name: secrets.token_urlsafe(30) for name in TENANT_PARAMETERS}
USER_IDS: Final = {name: f"user-{name}" for name in TENANT_PARAMETERS}
ROW_FIXTURE: Final = IsolationFixture(
    created_at="2026-12-26T00:00:00Z",
    check_json='{"method":"GET","url":"https://watchlamp.dev/"}',
    tenants={
        name: IsolationTenant(name=name, user_id=USER_IDS[name], org_id=f"ORG{index}", monitor_id=f"MON{index}")
        for index, name in enumerate(TENANT_PARAMETERS)
    },
)


@pytest.fixture
def credentials(dynamodb_resource: DynamoDBServiceResource) -> Table:
    """Create the identity tables in the mocked account and return the credentials table.

    Args:
        dynamodb_resource: The mocked DynamoDB service resource.

    Returns:
        The credentials table.
    """
    prefix = get_settings().dynamodb_table_prefix
    create_identity_tables(dynamodb_resource.meta.client, prefix)
    return dynamodb_resource.Table(f"{prefix}-credentials")


@pytest.fixture
def ssm(credentials: Table) -> SsmReader:
    """Write each account's parameter, as Terraform does, into the mocked SSM.

    Args:
        credentials: The credentials table, so both share one mocked account.

    Returns:
        The SSM client.
    """
    _ = credentials
    client = boto3.client("ssm")
    for name in TENANT_PARAMETERS:
        value = {"email": f"{name}@example.com", "password": PASSWORDS[name], "user_id": USER_IDS[name]}
        client.put_parameter(Name=f"{PREFIX}/{name}", Type="SecureString", Value=json.dumps(value))
    return client


def stored_secret(table: Table, name: str) -> str:
    """Read one account's stored password hash.

    Args:
        table: The credentials table.
        name: The account's key.

    Returns:
        The stored hash.
    """
    item = table.get_item(Key={"user_id": USER_IDS[name], "credential_type": PASSWORD_CREDENTIAL}).get("Item")
    assert item is not None
    return str(item["secret"])


def test_an_absent_credential_is_written_and_verifies(ssm: SsmReader, credentials: Table) -> None:
    outcome = seed_account(ssm, credentials, f"{PREFIX}/tenant-a")

    assert outcome == "written"
    assert verify_password(PASSWORDS["tenant-a"], stored_secret(credentials, "tenant-a"))


def test_a_current_credential_is_left_alone(ssm: SsmReader, credentials: Table) -> None:
    seed_account(ssm, credentials, f"{PREFIX}/tenant-a")
    first = stored_secret(credentials, "tenant-a")

    outcome = seed_account(ssm, credentials, f"{PREFIX}/tenant-a")

    assert outcome == "current"
    assert stored_secret(credentials, "tenant-a") == first


def test_a_stale_credential_is_replaced(ssm: SsmReader, credentials: Table) -> None:
    key = {"user_id": USER_IDS["tenant-b"], "credential_type": PASSWORD_CREDENTIAL}
    credentials.put_item(Item={**key, "secret": hash_password(secrets.token_urlsafe(30))})

    outcome = seed_account(ssm, credentials, f"{PREFIX}/tenant-b")

    assert outcome == "written"
    assert verify_password(PASSWORDS["tenant-b"], stored_secret(credentials, "tenant-b"))


def test_a_parameter_without_a_user_id_is_refused(ssm: SsmReader, credentials: Table) -> None:
    boto3.client("ssm").put_parameter(
        Name=f"{PREFIX}/tenant-a",
        Type="SecureString",
        Value=json.dumps({"email": "a@example.com", "password": PASSWORDS["tenant-a"]}),
        Overwrite=True,
    )

    with pytest.raises(ValueError, match="no user_id"):
        seed_account(ssm, credentials, f"{PREFIX}/tenant-a")


def test_seed_covers_every_account_under_the_prefix(ssm: SsmReader, credentials: Table) -> None:
    environ = {PREFIX_VARIABLE: f"{PREFIX}/", TABLE_VARIABLE: credentials.name}

    outcomes = seed(environ, ssm, boto3.resource("dynamodb").Table)

    assert outcomes == dict.fromkeys(TENANT_PARAMETERS, "written")


@pytest.mark.parametrize("missing", [PREFIX_VARIABLE, TABLE_VARIABLE])
def test_seed_does_nothing_unless_both_variables_are_set(ssm: SsmReader, credentials: Table, missing: str) -> None:
    environ = {PREFIX_VARIABLE: PREFIX, TABLE_VARIABLE: credentials.name}
    del environ[missing]

    assert seed(environ, ssm, boto3.resource("dynamodb").Table) == {}
    assert "Item" not in credentials.get_item(
        Key={"user_id": USER_IDS["tenant-a"], "credential_type": PASSWORD_CREDENTIAL}
    )


def test_main_seeds_and_prints_no_password_or_hash(
    ssm: SsmReader,
    credentials: Table,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _ = ssm
    monkeypatch.setenv(PREFIX_VARIABLE, PREFIX)
    monkeypatch.setenv(TABLE_VARIABLE, credentials.name)

    with caplog.at_level(logging.INFO, logger="e2e.seed_isolation"):
        assert main() == 0

    printed = caplog.text + "".join(capsys.readouterr())
    hashes = [stored_secret(credentials, name) for name in TENANT_PARAMETERS]
    assert "tenant-a: password credential written." in caplog.text
    for secret in [*PASSWORDS.values(), *hashes]:
        assert secret not in printed


@pytest.fixture
def users(credentials: Table, dynamodb_resource: DynamoDBServiceResource) -> Table:
    """Return the identity users table, created with the credentials table.

    Args:
        credentials: The credentials table, so the identity tables exist.
        dynamodb_resource: The mocked DynamoDB service resource.

    Returns:
        The users table.
    """
    _ = credentials
    return dynamodb_resource.Table(f"{get_settings().dynamodb_table_prefix}-users")


def row_environ(users: Table, table: Table) -> dict[str, str]:
    """Build the environment the workflow gives the row seeder.

    Args:
        users: The users table.
        table: The main table.

    Returns:
        The environment.
    """
    return {PREFIX_VARIABLE: PREFIX, USERS_TABLE_VARIABLE: users.name, MAIN_TABLE_VARIABLE: table.name}


def stored_rows(users: Table, table: Table, tenant: IsolationTenant) -> list[Mapping[str, object] | None]:
    """Read one account's user, monitor and counter rows.

    Args:
        users: The users table.
        table: The main table.
        tenant: The account.

    Returns:
        The three rows, None where absent.
    """
    return [
        users.get_item(Key={"id": tenant.user_id}).get("Item"),
        table.get_item(Key={"PK": f"ORG#{tenant.org_id}", "SK": f"MON#{tenant.monitor_id}"}).get("Item"),
        table.get_item(Key={"PK": f"ORG#{tenant.org_id}", "SK": "COUNTER#MON"}).get("Item"),
    ]


def test_seed_rows_writes_every_accounts_rows(ssm: SsmReader, users: Table, table: Table) -> None:
    outcomes = seed_rows(row_environ(users, table), ssm, boto3.resource("dynamodb").Table, ROW_FIXTURE)

    assert outcomes == {
        f"{name}/{kind}": "written" for name in TENANT_PARAMETERS for kind in ("user", "monitor", "monitor-counter")
    }
    for name, tenant in ROW_FIXTURE.tenants.items():
        assert stored_rows(users, table, tenant) == [
            user_item(ROW_FIXTURE, tenant, f"{name}@example.com"),
            monitor_item(ROW_FIXTURE, tenant),
            monitor_counter_item(tenant),
        ]


def test_seed_rows_is_idempotent_and_keeps_existing_rows(ssm: SsmReader, users: Table, table: Table) -> None:
    environ = row_environ(users, table)
    seed_rows(environ, ssm, boto3.resource("dynamodb").Table, ROW_FIXTURE)
    tenant = ROW_FIXTURE.tenants["tenant-a"]
    table.put_item(Item={**monitor_counter_item(tenant), "monitor_count": 3})
    before = {name: stored_rows(users, table, t) for name, t in ROW_FIXTURE.tenants.items()}

    outcomes = seed_rows(environ, ssm, boto3.resource("dynamodb").Table, ROW_FIXTURE)

    assert set(outcomes.values()) == {"present"}
    assert {name: stored_rows(users, table, t) for name, t in ROW_FIXTURE.tenants.items()} == before


@pytest.mark.parametrize("missing", [PREFIX_VARIABLE, USERS_TABLE_VARIABLE, MAIN_TABLE_VARIABLE])
def test_seed_rows_does_nothing_unless_every_variable_is_set(
    ssm: SsmReader, users: Table, table: Table, missing: str
) -> None:
    environ = row_environ(users, table)
    del environ[missing]

    assert seed_rows(environ, ssm, boto3.resource("dynamodb").Table, ROW_FIXTURE) == {}
    assert stored_rows(users, table, ROW_FIXTURE.tenants["tenant-a"]) == [None, None, None]


def test_seed_rows_refuses_a_user_id_the_fixture_does_not_name(ssm: SsmReader, users: Table, table: Table) -> None:
    tenants = dict(ROW_FIXTURE.tenants)
    tenants["tenant-a"] = IsolationTenant(name="tenant-a", user_id="someone-else", org_id="ORG0", monitor_id="MON0")
    fixture = IsolationFixture(created_at=ROW_FIXTURE.created_at, check_json=ROW_FIXTURE.check_json, tenants=tenants)

    with pytest.raises(ValueError, match="different user_id"):
        seed_rows(row_environ(users, table), ssm, boto3.resource("dynamodb").Table, fixture)
    assert users.scan()["Items"] == []


class RefusingTable:
    """A table whose every write is denied."""

    def put_item(self, *, Item: object, ConditionExpression: str) -> object:  # noqa: N803
        """Refuse the write.

        Args:
            Item: The item.
            ConditionExpression: The condition.

        Raises:
            ClientError: Always, as AccessDenied.
        """
        _ = (Item, ConditionExpression)
        raise ClientError({"Error": {"Code": "AccessDeniedException", "Message": "denied"}}, "PutItem")


def test_put_if_absent_raises_any_failure_but_an_existing_row() -> None:
    with pytest.raises(ClientError, match="AccessDenied"):
        put_if_absent(RefusingTable(), {"id": "x"}, "id")


def test_main_seeds_the_rows_and_logs_each_outcome(
    ssm: SsmReader,
    users: Table,
    table: Table,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    _ = ssm
    for name, value in row_environ(users, table).items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr("e2e.seed_isolation.load_fixture", lambda: ROW_FIXTURE)

    with caplog.at_level(logging.INFO, logger="e2e.seed_isolation"):
        assert main() == 0

    assert "tenant-a/monitor row written." in caplog.text
    assert users.get_item(Key={"id": USER_IDS["tenant-b"]}).get("Item") is not None
