"""The isolation seeder sets each account's password credential from SSM, once, and silently.

`e2e.seed_isolation` runs before the staging suite under the e2e role. It must write a
verifying bcrypt row when there is none or the stored one is stale, leave a current row
alone, do nothing when the workflow names no accounts, and never print a password or hash.
"""

from __future__ import annotations

import json
import logging
import secrets
from typing import TYPE_CHECKING, Final

import boto3
import pytest
from webbpulse.identity.glue import create_identity_tables
from webbpulse.security import hash_password, verify_password

from app.settings import get_settings
from e2e.isolation_tenants import PREFIX_VARIABLE, TENANT_PARAMETERS
from e2e.seed_isolation import PASSWORD_CREDENTIAL, TABLE_VARIABLE, main, seed, seed_account

if TYPE_CHECKING:
    from mypy_boto3_dynamodb.service_resource import DynamoDBServiceResource, Table

    from e2e.isolation_tenants import SsmReader

PREFIX: Final = "/watchlamp-test/e2e/isolation"
PASSWORDS: Final = {name: secrets.token_urlsafe(30) for name in TENANT_PARAMETERS}
USER_IDS: Final = {name: f"user-{name}" for name in TENANT_PARAMETERS}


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
