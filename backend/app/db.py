"""The DynamoDB tables this backend owns, each declared once as a shared `TableSpec`.

One declaration, so the test suite, the local table script and Terraform describe the
same shape. The single table has string `PK` and `SK` keys, on-demand billing and a TTL on
`expires_at`. API keys have a table of their own, in the shared package's shape.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Final

from webbpulse.dynamodb import KeyAttribute, Repository, TableSpec
from webbpulse.identity.api_keys import API_KEY_TABLE

if TYPE_CHECKING:
    from app.settings import Settings

TABLE: Final = "main"
"""The logical name of the single table."""

TTL_ATTRIBUTE: Final = "expires_at"
"""The attribute DynamoDB reads as each item's expiry, in epoch seconds."""

MAIN_TABLE: Final = TableSpec(
    TABLE,
    partition_key=KeyAttribute("PK"),
    sort_key=KeyAttribute("SK"),
    ttl_attribute=TTL_ATTRIBUTE,
)
"""The single table's keys, TTL and on-demand billing."""

ALL_TABLES: Final[tuple[TableSpec, ...]] = (MAIN_TABLE, API_KEY_TABLE)
"""Every table this backend owns, for the local script and the test suite."""


def repository(settings: Settings) -> Repository:
    """Return the repository over the single table for the given settings.

    Args:
        settings: The settings naming the table prefix and endpoint.

    Returns:
        A repository pointed at DynamoDB Local when an endpoint is set.
    """
    return Repository(
        TABLE,
        prefix=settings.dynamodb_table_prefix,
        endpoint_url=settings.dynamodb_endpoint_url,
    )
