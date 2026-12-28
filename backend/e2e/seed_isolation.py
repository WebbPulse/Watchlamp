"""Write the deployed isolation accounts' rows and password credentials.

Terraform writes each account's password only into a write-only SecureString parameter, so
no password or hash of one ever reaches state or a plan. This step, run by the e2e workflow
before the suite under the stage's e2e role, reads each parameter inside AWS and writes the
account's bcrypt credential row only when the stored hash does not already verify. It also
writes each account's user, monitor and monitor-counter rows from the shared fixture, each
only when absent, with a conditional put that reads nothing back; Terraform cannot manage
those rows because the plan role may not read table items. It is idempotent, prints no
password or hash, and does nothing unless its variables are set, which the workflow does on
staging and production.

Run it as `python -m e2e.seed_isolation`.
"""

from __future__ import annotations

import logging
import os
import sys
from typing import TYPE_CHECKING, Final, Literal, Protocol

from botocore.exceptions import ClientError
from webbpulse.dynamodb import now_iso
from webbpulse.identity.flows import PASSWORD_CREDENTIAL_TYPE as PASSWORD_CREDENTIAL
from webbpulse.security import hash_password, verify_password

from e2e.isolation_rows import (
    IsolationFixture,
    RowKind,
    RowValue,
    load_fixture,
    monitor_counter_item,
    monitor_item,
    user_item,
)
from e2e.isolation_tenants import PREFIX_VARIABLE, TENANT_PARAMETERS, SsmReader, read_credential

if TYPE_CHECKING:
    from collections.abc import Mapping

TABLE_VARIABLE: Final = "E2E_ISOLATION_CREDENTIALS_TABLE"
"""Names the identity credentials table the accounts' password rows live in."""

USERS_TABLE_VARIABLE: Final = "E2E_ISOLATION_USERS_TABLE"
"""Names the identity users table the accounts' user rows live in."""

MAIN_TABLE_VARIABLE: Final = "E2E_ISOLATION_MAIN_TABLE"
"""Names the main table the accounts' monitor and monitor-counter rows live in."""

SeedOutcome = Literal["current", "written"]

RowOutcome = Literal["present", "written"]

CONDITIONAL_CHECK_FAILED: Final = "ConditionalCheckFailedException"

LOGGER: Final = logging.getLogger("e2e.seed_isolation")


class CredentialTable(Protocol):
    """The part of a boto3 DynamoDB table resource the seeder uses."""

    def get_item(self, *, Key: Mapping[str, str], ConsistentRead: bool) -> Mapping[str, object]:  # noqa: N803
        """Read one item.

        Args:
            Key: The item's key.
            ConsistentRead: Whether to read consistently.

        Returns:
            The response, whose `Item` is the item when it exists.
        """
        ...

    def put_item(self, *, Item: Mapping[str, str]) -> object:  # noqa: N803
        """Write one item.

        Args:
            Item: The item.

        Returns:
            The response.
        """
        ...


class RowTable(Protocol):
    """The part of a boto3 DynamoDB table resource the row seeder uses."""

    def put_item(self, *, Item: Mapping[str, RowValue], ConditionExpression: str) -> object:  # noqa: N803
        """Write one item when its condition holds.

        Args:
            Item: The item.
            ConditionExpression: The condition the existing item must meet.

        Returns:
            The response.
        """
        ...


class TableFactory(Protocol):
    """Opens a DynamoDB table resource by name."""

    def __call__(self, name: str, /) -> CredentialTable:
        """Open the table.

        Args:
            name: The table's name.

        Returns:
            The table.
        """
        ...


def seed_account(ssm: SsmReader, table: CredentialTable, parameter: str) -> SeedOutcome:
    """Make one account's password credential match its SSM parameter.

    Args:
        ssm: A boto3 SSM client.
        table: The identity credentials table.
        parameter: The account's parameter's full name.

    Returns:
        `current` when the stored hash already verifies, `written` when it was set.

    Raises:
        ValueError: When the parameter names no user id.
    """
    credential = read_credential(ssm, parameter)
    if not credential.user_id:
        msg = f"{parameter} carries no user_id, so its credential row cannot be keyed."
        raise ValueError(msg)
    password = credential.password.get_secret_value()
    key = {"user_id": credential.user_id, "credential_type": PASSWORD_CREDENTIAL}
    stored = table.get_item(Key=key, ConsistentRead=True).get("Item")
    if isinstance(stored, dict) and verify_password(password, str(stored.get("secret", ""))):
        return "current"
    now = now_iso()
    table.put_item(Item={**key, "secret": hash_password(password), "created_at": now, "updated_at": now})
    return "written"


def seed(environ: Mapping[str, str], ssm: SsmReader, table_for: TableFactory) -> dict[str, SeedOutcome]:
    """Seed every isolation account the environment names, or none when it names none.

    Args:
        environ: The process environment.
        ssm: A boto3 SSM client.
        table_for: Opens the credentials table by name.

    Returns:
        Each account's outcome by parameter name; empty when either variable is unset.
    """
    prefix = environ.get(PREFIX_VARIABLE, "").strip().rstrip("/")
    table_name = environ.get(TABLE_VARIABLE, "").strip()
    if not prefix or not table_name:
        return {}
    table = table_for(table_name)
    return {parameter: seed_account(ssm, table, f"{prefix}/{parameter}") for parameter in TENANT_PARAMETERS}


class RowTableFactory(Protocol):
    """Opens a DynamoDB table resource for row writes by name."""

    def __call__(self, name: str, /) -> RowTable:
        """Open the table.

        Args:
            name: The table's name.

        Returns:
            The table.
        """
        ...


def put_if_absent(table: RowTable, item: Mapping[str, RowValue], key_attribute: str) -> RowOutcome:
    """Write one row unless a row with its key already exists, reading nothing back.

    Args:
        table: The table.
        item: The row.
        key_attribute: The table's partition key attribute.

    Returns:
        `present` when the row already existed, `written` when it was put.

    Raises:
        ClientError: When the write fails for any reason but the row existing.
    """
    try:
        table.put_item(Item=item, ConditionExpression=f"attribute_not_exists({key_attribute})")
    except ClientError as error:
        if error.response.get("Error", {}).get("Code") == CONDITIONAL_CHECK_FAILED:
            return "present"
        raise
    return "written"


def seed_rows(
    environ: Mapping[str, str],
    ssm: SsmReader,
    table_for: RowTableFactory,
    fixture: IsolationFixture | None = None,
) -> dict[str, RowOutcome]:
    """Write every isolation account's user, monitor and monitor-counter rows that are absent.

    Args:
        environ: The process environment.
        ssm: A boto3 SSM client, for each account's email and user id.
        table_for: Opens a table by name.
        fixture: The shared fixture; read from `infra/templates/` when omitted.

    Returns:
        Each row's outcome as `<account>/<kind>`; empty when any variable is unset.

    Raises:
        ValueError: When an account's SSM user id differs from the fixture's.
    """
    prefix = environ.get(PREFIX_VARIABLE, "").strip().rstrip("/")
    users_name = environ.get(USERS_TABLE_VARIABLE, "").strip()
    main_name = environ.get(MAIN_TABLE_VARIABLE, "").strip()
    if not prefix or not users_name or not main_name:
        return {}
    shared = fixture or load_fixture()
    users = table_for(users_name)
    main_table = table_for(main_name)
    outcomes: dict[str, RowOutcome] = {}
    for name in TENANT_PARAMETERS:
        tenant = shared.tenants[name]
        credential = read_credential(ssm, f"{prefix}/{name}")
        if credential.user_id != tenant.user_id:
            msg = f"{prefix}/{name} names a different user_id than the isolation fixture."
            raise ValueError(msg)
        rows: tuple[tuple[RowKind, RowTable, Mapping[str, RowValue], str], ...] = (
            ("user", users, user_item(shared, tenant, credential.email), "id"),
            ("monitor", main_table, monitor_item(shared, tenant), "PK"),
            ("monitor-counter", main_table, monitor_counter_item(tenant), "PK"),
        )
        for kind, table, item, key_attribute in rows:
            outcomes[f"{name}/{kind}"] = put_if_absent(table, item, key_attribute)
    return outcomes


def main() -> int:
    """Seed the accounts with the ambient AWS credentials and report each outcome.

    Returns:
        The process exit code.
    """
    import boto3  # noqa: PLC0415

    logging.basicConfig(level=logging.INFO, format="%(message)s")
    session = boto3.session.Session()
    dynamodb = session.resource("dynamodb")
    ssm = session.client("ssm")
    rows = seed_rows(os.environ, ssm, dynamodb.Table)
    if not rows:
        LOGGER.info(
            "%s, %s or %s is unset; no isolation rows to seed.",
            PREFIX_VARIABLE,
            USERS_TABLE_VARIABLE,
            MAIN_TABLE_VARIABLE,
        )
    for row, outcome in rows.items():
        LOGGER.info("%s row %s.", row, outcome)
    outcomes = seed(os.environ, ssm, dynamodb.Table)
    if not outcomes:
        LOGGER.info("%s or %s is unset; no isolation accounts to seed.", PREFIX_VARIABLE, TABLE_VARIABLE)
    for parameter, outcome in outcomes.items():
        LOGGER.info("%s: password credential %s.", parameter, outcome)
    return 0


if __name__ == "__main__":
    sys.exit(main())
