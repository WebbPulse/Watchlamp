"""Stored check results: one item per check a monitor ran, kept for `RETENTION_DAYS`.

Each item is `ORG#<org>#RESULTS#<monitor>` / `RES#<checked_at>#<region>#<role>`, where the
timestamp is fixed-width UTC so a monitor's results sort by when they ran and `role` tells a
primary check from a second-region confirmation. The key is derived from the result alone,
so a redelivered result lands on the item already stored: the write is conditional, and only
the first one reports itself as new. Every item carries a TTL on `expires_at`, so old results
expire on their own.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Final, Literal

from boto3.dynamodb.conditions import Attr, Key
from pydantic import BaseModel, ConfigDict
from webbpulse.dynamodb import ConditionFailed, Repository, ttl_at

from app.db import TABLE, TTL_ATTRIBUTE
from app.domains.checks.models import CheckResult  # noqa: TC001

if TYPE_CHECKING:
    from collections.abc import Mapping
    from typing import Any

    from app.settings import Settings

RESULT_PREFIX: Final = "RES#"
RETENTION_DAYS: Final = 30
"""How long a result is kept after its check ran."""

ResultRole = Literal["primary", "confirm"]


class StoredCheckResult(BaseModel):
    """One check result as stored for its monitor.

    Attributes:
        monitor_id: The monitor the check ran for.
        result: What the check found.
        is_confirmation: True for a second-region confirmation.
        in_maintenance: True when a maintenance window covered the monitor.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    monitor_id: str
    result: CheckResult
    is_confirmation: bool
    in_maintenance: bool


def results_pk(org_id: str, monitor_id: str) -> str:
    """Return the partition holding one monitor's results.

    Args:
        org_id: The monitor's org.
        monitor_id: The monitor.

    Returns:
        The partition key.
    """
    return f"ORG#{org_id}#RESULTS#{monitor_id}"


def result_sk(checked_at: datetime, region: str, *, is_confirmation: bool) -> str:
    """Return the sort key of one result.

    Args:
        checked_at: When the check ran, timezone-aware.
        region: The region it ran from.
        is_confirmation: True for a second-region confirmation.

    Returns:
        The sort key, ordered by when the check ran.
    """
    role: ResultRole = "confirm" if is_confirmation else "primary"
    stamp = checked_at.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    return f"{RESULT_PREFIX}{stamp}#{region}#{role}"


def expiry(checked_at: datetime) -> int:
    """Return when a result expires, in epoch seconds.

    Args:
        checked_at: When the check ran, timezone-aware.

    Returns:
        `RETENTION_DAYS` after the check ran.
    """
    return ttl_at(checked_at + timedelta(days=RETENTION_DAYS))


def _from_item(item: Mapping[str, Any]) -> StoredCheckResult:
    """Read a stored result back from its item.

    Args:
        item: The stored item.

    Returns:
        The stored result.
    """
    return StoredCheckResult.model_validate(
        {
            "monitor_id": item["monitor_id"],
            "result": item["result"],
            "is_confirmation": item["is_confirmation"],
            "in_maintenance": item["in_maintenance"],
        },
    )


class ResultRepository(Repository):
    """Each monitor's check results, newest readable first."""

    logical_name = TABLE

    def record(self, org_id: str, stored: StoredCheckResult) -> bool:
        """Store one result unless it is already stored.

        Args:
            org_id: The monitor's org.
            stored: The result.

        Returns:
            True when this call stored it, False when a redelivery found it already there.
        """
        result = stored.result
        item: dict[str, Any] = {
            "PK": results_pk(org_id, stored.monitor_id),
            "SK": result_sk(result.checked_at, result.region, is_confirmation=stored.is_confirmation),
            "monitor_id": stored.monitor_id,
            "result": result.model_dump(mode="json"),
            "is_confirmation": stored.is_confirmation,
            "in_maintenance": stored.in_maintenance,
            TTL_ATTRIBUTE: expiry(result.checked_at),
        }
        try:
            self.put(item, condition=Attr("PK").not_exists())
        except ConditionFailed:
            return False
        return True

    def recent_page(
        self, org_id: str, monitor_id: str, *, limit: int, start_key: dict[str, Any] | None
    ) -> tuple[list[StoredCheckResult], dict[str, Any] | None]:
        """Read one page of a monitor's results, newest first.

        Args:
            org_id: The monitor's org.
            monitor_id: The monitor.
            limit: The most results to return.
            start_key: Where the previous page stopped, or None for the first page.

        Returns:
            The results and the key to resume after, None when there are no more.
        """
        page = self.query(
            Key("PK").eq(results_pk(org_id, monitor_id)) & Key("SK").begins_with(RESULT_PREFIX),
            limit=limit,
            start_key=start_key,
            ascending=False,
        )
        return [_from_item(item) for item in page.items], page.last_evaluated_key


def result_repository(settings: Settings) -> ResultRepository:
    """Return the result repository over the single table for the given settings.

    Args:
        settings: The settings naming the table prefix and endpoint.

    Returns:
        A repository pointed at DynamoDB Local when an endpoint is set.
    """
    return ResultRepository(prefix=settings.dynamodb_table_prefix, endpoint_url=settings.dynamodb_endpoint_url)
