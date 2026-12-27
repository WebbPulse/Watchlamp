"""Set the staging isolation accounts' password credentials from their SSM parameters.

Terraform writes each account's user, org and monitor rows, and writes its password only
into a write-only SecureString parameter, so no password or hash of one ever reaches state
or a plan. This step, run by the e2e workflow before the suite under the staging e2e role,
reads each parameter inside AWS, and writes the account's bcrypt credential row only when
the stored hash does not already verify. It is idempotent, prints no password or hash, and
does nothing unless both its variables are set, which the workflow does on staging alone.

Run it as `python -m e2e.seed_isolation`.
"""

from __future__ import annotations

import logging
import os
import sys
from typing import TYPE_CHECKING, Final, Literal, Protocol

from webbpulse.dynamodb import now_iso
from webbpulse.identity.flows import PASSWORD_CREDENTIAL_TYPE as PASSWORD_CREDENTIAL
from webbpulse.security import hash_password, verify_password

from e2e.isolation_tenants import PREFIX_VARIABLE, TENANT_PARAMETERS, SsmReader, read_credential

if TYPE_CHECKING:
    from collections.abc import Mapping

TABLE_VARIABLE: Final = "E2E_ISOLATION_CREDENTIALS_TABLE"
"""Names the identity credentials table the accounts' password rows live in."""

SeedOutcome = Literal["current", "written"]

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


def main() -> int:
    """Seed the accounts with the ambient AWS credentials and report each outcome.

    Returns:
        The process exit code.
    """
    import boto3  # noqa: PLC0415

    logging.basicConfig(level=logging.INFO, format="%(message)s")
    session = boto3.session.Session()
    dynamodb = session.resource("dynamodb")
    outcomes = seed(os.environ, session.client("ssm"), dynamodb.Table)
    if not outcomes:
        LOGGER.info("%s or %s is unset; no isolation accounts to seed.", PREFIX_VARIABLE, TABLE_VARIABLE)
    for parameter, outcome in outcomes.items():
        LOGGER.info("%s: password credential %s.", parameter, outcome)
    return 0


if __name__ == "__main__":
    sys.exit(main())
