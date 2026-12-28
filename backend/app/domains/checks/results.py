"""Stored check results: one item per check a monitor ran, kept for `RETENTION_DAYS`.

Each item is `ORG#<org>#RESULTS#<monitor>` / `RES#<checked_at>#<region>#<role>`, where the
timestamp is fixed-width UTC so a monitor's results sort by when they ran and `role` tells a
primary check from a second-region confirmation. The key is derived from the result alone,
so a redelivered result lands on the item already stored: the write is conditional, and only
the first one reports itself as new. Every item carries a TTL on `expires_at`, so old results
expire on their own.

A time window narrows the sort key, so it costs nothing extra. An outcome or region filter is
a filter on the items read, so a filtered page reads at most `MAX_PAGE_READS` query pages to
fill itself and may come back short with a cursor, and its count is a bounded lower bound.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Final, Literal, Self

from boto3.dynamodb.conditions import Attr, ConditionBase, Key
from pydantic import BaseModel, ConfigDict
from webbpulse.dynamodb import ConditionFailed, Repository, ttl_at
from webbpulse.listing import ListTotal, count_within_budget

from app.db import TABLE, TTL_ATTRIBUTE
from app.domains.checks.models import CheckResult, ErrorKind, Outcome, Timings
from app.settings import Settings

RESULT_PREFIX: Final = "RES#"
RESULT_PREFIX_END: Final = "RES#~"
"""Sorts after every result's sort key, closing a window with no upper bound."""
RETENTION_DAYS: Final = 30
"""How long a result is kept after its check ran."""
MAX_PAGE_READS: Final = 5
"""The most query pages one filtered page reads while it fills."""

ResultRole = Literal["primary", "confirm"]
ResultEntryRole = Literal["primary", "confirmation"]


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


def _stamp(moment: datetime) -> str:
    """Render a moment as the fixed-width UTC stamp the sort key carries.

    Args:
        moment: A timezone-aware moment.

    Returns:
        The stamp.
    """
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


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
    return f"{RESULT_PREFIX}{_stamp(checked_at)}#{region}#{role}"


class ResultEntry(BaseModel):
    """One stored check result as the API serves it.

    It carries no response body, header value, error message or final URL, only what the
    check found.

    Attributes:
        checked_at: When the check ran.
        region: The region it ran from.
        role: `primary` for the monitor's scheduled check, `confirmation` for a second
            region's confirming check.
        outcome: What the check found.
        status_code: The final response's status, None when no response came back.
        latency_ms: The total response time in milliseconds.
        timings: Phase timings of the final request.
        error_kind: Why the check failed, None when it did not.
        in_maintenance: True when a maintenance window covered the monitor.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    checked_at: datetime
    region: str
    role: ResultEntryRole
    outcome: Outcome
    status_code: int | None
    latency_ms: float
    timings: Timings
    error_kind: ErrorKind | None
    in_maintenance: bool

    @classmethod
    def from_stored(cls, stored: StoredCheckResult) -> Self:
        """Build the served entry from a stored result.

        Args:
            stored: The stored result.

        Returns:
            The entry.
        """
        result = stored.result
        return cls(
            checked_at=result.checked_at,
            region=result.region,
            role="confirmation" if stored.is_confirmation else "primary",
            outcome=result.outcome,
            status_code=result.status_code,
            latency_ms=result.latency_ms,
            timings=result.timings,
            error_kind=result.error_kind,
            in_maintenance=stored.in_maintenance,
        )


@dataclass(frozen=True, slots=True)
class ResultQuery:
    """Which of a monitor's results to read.

    Attributes:
        outcome: Only results with this outcome, or None for every outcome.
        region: Only results from this region, or None for every region.
        since: Only checks that ran at or after this moment, timezone-aware.
        until: Only checks that ran at or before this moment, timezone-aware.
    """

    outcome: Outcome | None = None
    region: str | None = None
    since: datetime | None = None
    until: datetime | None = None

    def scope(self) -> str:
        """Return what a cursor is bound to, so it only resumes the same window and filters.

        Returns:
            The window's bounds and the filters as text.
        """
        since = _stamp(self.since) if self.since is not None else ""
        until = _stamp(self.until) if self.until is not None else ""
        return f"{since}..{until}#{self.outcome or ''}#{self.region or ''}"

    def key_condition(self, org_id: str, monitor_id: str) -> ConditionBase:
        """Return the key condition reading the monitor's results within the window.

        Args:
            org_id: The monitor's org.
            monitor_id: The monitor.

        Returns:
            The key condition.
        """
        partition = Key("PK").eq(results_pk(org_id, monitor_id))
        if self.since is None and self.until is None:
            return partition & Key("SK").begins_with(RESULT_PREFIX)
        low = f"{RESULT_PREFIX}{_stamp(self.since)}" if self.since is not None else RESULT_PREFIX
        high = f"{RESULT_PREFIX}{_stamp(self.until)}#~" if self.until is not None else RESULT_PREFIX_END
        return partition & Key("SK").between(low, high)

    def filter_expression(self) -> ConditionBase | None:
        """Return the filter on the items read, or None when only the window applies.

        Returns:
            The filter expression.
        """
        conditions: list[ConditionBase] = []
        if self.outcome is not None:
            conditions.append(Attr("result.outcome").eq(self.outcome))
        if self.region is not None:
            conditions.append(Attr("result.region").eq(self.region))
        if not conditions:
            return None
        combined = conditions[0]
        for condition in conditions[1:]:
            combined &= condition
        return combined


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

    def page(
        self,
        org_id: str,
        monitor_id: str,
        query: ResultQuery,
        *,
        limit: int,
        start_key: dict[str, Any] | None,
    ) -> tuple[list[StoredCheckResult], dict[str, Any] | None]:
        """Read one page of a monitor's results that match a query, newest first.

        Each read asks only for the results still needed, so a page never holds more than
        `limit` and the cursor resumes exactly after the last result read. A filtered page
        stops after `MAX_PAGE_READS` reads, short if it must, with a cursor to go on.

        Args:
            org_id: The monitor's org.
            monitor_id: The monitor.
            query: The window and filters.
            limit: The most results to return.
            start_key: Where the previous page stopped, or None for the first page.

        Returns:
            The results and the key to resume after, None when there are no more.
        """
        key_condition = query.key_condition(org_id, monitor_id)
        filter_expression = query.filter_expression()
        found: list[StoredCheckResult] = []
        cursor = start_key
        for _ in range(MAX_PAGE_READS):
            page = self.query(
                key_condition,
                filter_expression=filter_expression,
                limit=limit - len(found),
                start_key=cursor,
                ascending=False,
            )
            found.extend(_from_item(item) for item in page.items)
            cursor = page.last_evaluated_key
            if cursor is None or len(found) >= limit:
                break
        return found, cursor

    def total(self, org_id: str, monitor_id: str, query: ResultQuery) -> ListTotal:
        """Count a monitor's results that match a query, within a bounded read budget.

        Args:
            org_id: The monitor's org.
            monitor_id: The monitor.
            query: The window and filters.

        Returns:
            The exact count, or a lower bound when the budget ran out first.
        """
        pages = self.count_pages(query.key_condition(org_id, monitor_id), filter_expression=query.filter_expression())
        return count_within_budget(pages)


def result_repository(settings: Settings) -> ResultRepository:
    """Return the result repository over the single table for the given settings.

    Args:
        settings: The settings naming the table prefix and endpoint.

    Returns:
        A repository pointed at DynamoDB Local when an endpoint is set.
    """
    return ResultRepository(prefix=settings.dynamodb_table_prefix, endpoint_url=settings.dynamodb_endpoint_url)
