"""Stored check results against the mocked table."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import pytest
from webbpulse.listing import DEFAULT_COUNT_PAGE_BUDGET, ListTotal
from webbpulse.pagination import PageResult

from app.db import TTL_ATTRIBUTE
from app.domains.checks.models import CheckResult, Timings
from app.domains.checks.results import RETENTION_DAYS, ResultQuery, ResultRepository, StoredCheckResult
from app.settings import get_settings

if TYPE_CHECKING:
    from mypy_boto3_dynamodb.service_resource import Table

ORG = "org-a"
MONITOR = "mon-1"
T0 = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)


@pytest.fixture
def results(table: Table) -> ResultRepository:
    """Return the result repository over the mocked table.

    Args:
        table: The created single table.

    Returns:
        The repository.
    """
    _ = table
    settings = get_settings()
    return ResultRepository(prefix=settings.dynamodb_table_prefix, endpoint_url=settings.dynamodb_endpoint_url)


def stored(
    checked_at: datetime, *, monitor_id: str = MONITOR, region: str = "us-west-2", is_confirmation: bool = False
) -> StoredCheckResult:
    """Build a stored result.

    Args:
        checked_at: When the check ran.
        monitor_id: The monitor.
        region: The region it ran from.
        is_confirmation: True for a confirmation.

    Returns:
        The stored result.
    """
    return StoredCheckResult(
        monitor_id=monitor_id,
        result=CheckResult(
            outcome="down",
            status_code=503,
            latency_ms=12.5,
            timings=Timings(dns_ms=1.5, ttfb_ms=10.0),
            error_kind="status_mismatch",
            error_detail="503 is not expected",
            final_url="https://example.com/",
            region=region,
            checked_at=checked_at,
        ),
        is_confirmation=is_confirmation,
        in_maintenance=False,
    )


def test_a_result_reads_back_as_stored(results: ResultRepository) -> None:
    """Every field of the result survives the round trip."""
    result = stored(T0)

    assert results.record(ORG, result) is True

    assert results.page(ORG, MONITOR, ResultQuery(), limit=10, start_key=None) == ([result], None)


def test_a_redelivered_result_is_stored_once(results: ResultRepository, table: Table) -> None:
    """The second write of the same result reports it was already there and adds no item."""
    assert results.record(ORG, stored(T0)) is True

    assert results.record(ORG, stored(T0)) is False
    assert table.scan()["Count"] == 1


def test_a_confirmation_at_the_same_instant_is_its_own_result(results: ResultRepository) -> None:
    """A primary check and a confirmation never overwrite each other."""
    assert results.record(ORG, stored(T0)) is True
    assert results.record(ORG, stored(T0, region="us-east-1", is_confirmation=True)) is True

    page, _ = results.page(ORG, MONITOR, ResultQuery(), limit=10, start_key=None)
    assert len(page) == 2


def test_each_result_expires_after_the_retention(results: ResultRepository, table: Table) -> None:
    """The item carries a TTL `RETENTION_DAYS` after its check ran."""
    results.record(ORG, stored(T0))

    [item] = table.scan()["Items"]
    assert item[TTL_ATTRIBUTE] == int((T0 + timedelta(days=RETENTION_DAYS)).timestamp())


def test_a_monitors_results_page_newest_first(results: ResultRepository) -> None:
    """Pages walk back from the newest result, and other monitors are left out."""
    for seconds in (0, 30, 59, 60, 61):
        results.record(ORG, stored(T0 + timedelta(seconds=seconds, microseconds=seconds * 1000)))
    results.record(ORG, stored(T0 + timedelta(hours=1), monitor_id="mon-2"))

    first, cursor = results.page(ORG, MONITOR, ResultQuery(), limit=3, start_key=None)
    second, last = results.page(ORG, MONITOR, ResultQuery(), limit=3, start_key=cursor)

    seen = [entry.result.checked_at - T0 for entry in [*first, *second]]
    assert seen == [timedelta(seconds=s, microseconds=s * 1000) for s in (61, 60, 59, 30, 0)]
    assert last is None


def test_a_count_past_its_budget_is_a_lower_bound(results: ResultRepository, monkeypatch: pytest.MonkeyPatch) -> None:
    """A count that spends its read budget reports what it counted as a lower bound."""

    def endless(cursor: int | None) -> PageResult[int, int]:
        """Count two matches on every page and always offer another.

        Args:
            cursor: The previous page's number.

        Returns:
            The page's count.
        """
        return PageResult(items=[2], next_cursor=(cursor or 0) + 1)

    monkeypatch.setattr(results, "count_pages", lambda *_args, **_kwargs: endless)

    total = results.total(ORG, MONITOR, ResultQuery(outcome="down"))

    assert total == ListTotal.at_least(2 * DEFAULT_COUNT_PAGE_BUDGET)
