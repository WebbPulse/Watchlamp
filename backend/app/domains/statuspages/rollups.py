"""Daily uptime rollups: one counter item per monitor per UTC day, on the single table.

Each item is `ORG#<org>#ROLLUP#<monitor>` / `DAY#<YYYY-MM-DD>` and holds two counters,
`checks` and `failures`. A check adds to them with one `UpdateItem`, so no row is written
per check and a day's item exists only once its first check ran. Every item carries a TTL a
little past the history a status page shows, so old days expire on their own.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from typing import TYPE_CHECKING, Final

from boto3.dynamodb.conditions import Key
from webbpulse.dynamodb import Repository, ttl_at

from app.db import TABLE, TTL_ATTRIBUTE
from app.domains.statuspages.uptime import HISTORY_DAYS, DailyRollup

if TYPE_CHECKING:
    from collections.abc import Mapping
    from typing import Any

    from app.settings import Settings

DAY_PREFIX: Final = "DAY#"
RETENTION_DAYS: Final = HISTORY_DAYS + 7
"""How long a day's item is kept after the day ends, a week past the history shown."""


def rollup_pk(org_id: str, monitor_id: str) -> str:
    """Return the partition holding one monitor's daily rollups.

    Args:
        org_id: The monitor's org.
        monitor_id: The monitor.

    Returns:
        The partition key.
    """
    return f"ORG#{org_id}#ROLLUP#{monitor_id}"


def rollup_key(org_id: str, monitor_id: str, day: date) -> dict[str, str]:
    """Return the key of one monitor's rollup for one day.

    Args:
        org_id: The monitor's org.
        monitor_id: The monitor.
        day: The UTC day.

    Returns:
        The `PK` and `SK` pair.
    """
    return {"PK": rollup_pk(org_id, monitor_id), "SK": f"{DAY_PREFIX}{day.isoformat()}"}


def expiry(day: date) -> int:
    """Return when a day's item expires, in epoch seconds.

    Args:
        day: The UTC day.

    Returns:
        The end of the day plus `RETENTION_DAYS`.
    """
    return ttl_at(datetime.combine(day + timedelta(days=RETENTION_DAYS + 1), time.min, tzinfo=UTC))


def _from_item(item: Mapping[str, Any]) -> DailyRollup:
    """Read a rollup back from its item.

    Args:
        item: The stored item.

    Returns:
        The rollup.
    """
    day = date.fromisoformat(str(item["SK"]).removeprefix(DAY_PREFIX))
    return DailyRollup(day=day, checks=int(item.get("checks", 0)), failures=int(item.get("failures", 0)))


class RollupRepository(Repository):
    """Each monitor's daily check and failure counters."""

    logical_name = TABLE

    def record(self, org_id: str, monitor_id: str, checked_at: datetime, *, failed: bool) -> None:
        """Count one check on the UTC day it ran.

        Args:
            org_id: The monitor's org.
            monitor_id: The monitor.
            checked_at: When the check ran, timezone-aware.
            failed: Whether the check counts as a failure.
        """
        day = checked_at.astimezone(UTC).date()
        self.update(
            rollup_key(org_id, monitor_id, day),
            update_expression="ADD checks :one, failures :failed SET #ttl = :ttl",
            expression_values={":one": 1, ":failed": 1 if failed else 0, ":ttl": expiry(day)},
            expression_names={"#ttl": TTL_ATTRIBUTE},
        )

    def history(self, org_id: str, monitor_id: str, today: date, days: int = HISTORY_DAYS) -> list[DailyRollup]:
        """Read a monitor's rollups for the days a history covers.

        Args:
            org_id: The monitor's org.
            monitor_id: The monitor.
            today: The last day, in UTC.
            days: How many days, ending with today.

        Returns:
            The days that have a rollup, oldest first.
        """
        first = today - timedelta(days=days - 1)
        days_in_range = self.query_pages(
            Key("PK").eq(rollup_pk(org_id, monitor_id))
            & Key("SK").between(f"{DAY_PREFIX}{first.isoformat()}", f"{DAY_PREFIX}{today.isoformat()}")
        )
        items = self.iter_all(days_in_range, reason="completeness-check")
        return [_from_item(item) for item in items]


def rollup_repository(settings: Settings) -> RollupRepository:
    """Return the rollup repository over the single table for the given settings.

    Args:
        settings: The settings naming the table prefix and endpoint.

    Returns:
        A repository pointed at DynamoDB Local when an endpoint is set.
    """
    return RollupRepository(prefix=settings.dynamodb_table_prefix, endpoint_url=settings.dynamodb_endpoint_url)
