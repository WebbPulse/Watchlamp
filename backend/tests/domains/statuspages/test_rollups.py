"""Daily rollup counters against the mocked table."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta, timezone
from typing import TYPE_CHECKING

import pytest

from app.db import TTL_ATTRIBUTE
from app.domains.checks.response_times import BUCKET_BOUNDS_MS, ResponseTimeHistogram
from app.domains.statuspages.rollups import RETENTION_DAYS, RollupRepository, rollup_key
from app.domains.statuspages.uptime import DailyRollup
from app.settings import get_settings

if TYPE_CHECKING:
    from mypy_boto3_dynamodb.service_resource import Table

ORG = "org-a"
MONITOR = "mon-1"
DAY = date(2026, 12, 9)
NOON = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
PACIFIC = timezone(timedelta(hours=-8))


@pytest.fixture
def rollups(table: Table) -> RollupRepository:
    """Return the rollup repository over the mocked table.

    Args:
        table: The created single table.

    Returns:
        The repository.
    """
    _ = table
    settings = get_settings()
    return RollupRepository(prefix=settings.dynamodb_table_prefix, endpoint_url=settings.dynamodb_endpoint_url)


def test_checks_accumulate_on_one_item_per_day(rollups: RollupRepository, table: Table) -> None:
    """Every check on a day adds to the same item, and only failures add to the failure count."""
    for minute, failed in enumerate([False, True, False, True, False]):
        rollups.record(ORG, MONITOR, NOON + timedelta(minutes=minute), failed=failed)

    assert rollups.history(ORG, MONITOR, DAY, days=1) == [DailyRollup(day=DAY, checks=5, failures=2)]
    assert table.scan()["Count"] == 1


def test_the_day_is_the_utc_day_the_check_ran(rollups: RollupRepository) -> None:
    """A check late in a UTC-8 evening lands on the next UTC day."""
    rollups.record(ORG, MONITOR, datetime(2026, 12, 8, 20, 0, tzinfo=PACIFIC), failed=False)

    assert rollups.history(ORG, MONITOR, DAY, days=2) == [DailyRollup(day=DAY, checks=1, failures=0)]


def test_history_reads_only_the_window_oldest_first(rollups: RollupRepository) -> None:
    """Days before the window, and other monitors, are left out."""
    for offset in (0, 1, 5):
        rollups.record(ORG, MONITOR, NOON - timedelta(days=offset), failed=offset == 1)
    rollups.record(ORG, "mon-2", NOON, failed=True)

    assert rollups.history(ORG, MONITOR, DAY, days=3) == [
        DailyRollup(day=DAY - timedelta(days=1), checks=1, failures=1),
        DailyRollup(day=DAY, checks=1, failures=0),
    ]


def test_each_day_expires_a_week_past_the_history(rollups: RollupRepository, table: Table) -> None:
    """The TTL lands after the last day a page could show it."""
    rollups.record(ORG, MONITOR, NOON, failed=False)

    item = table.get_item(Key=rollup_key(ORG, MONITOR, DAY)).get("Item")
    assert item is not None
    expected = datetime.combine(DAY + timedelta(days=RETENTION_DAYS + 1), datetime.min.time(), tzinfo=UTC)
    assert int(str(item[TTL_ATTRIBUTE])) == int(expected.timestamp())


def test_response_times_count_on_the_same_item(rollups: RollupRepository, table: Table) -> None:
    """Each response time adds to its bucket, and a check without one adds to none."""
    for minute, latency_ms in enumerate([40.0, 50.0, 50.1, 99_000.0, None]):
        rollups.record(ORG, MONITOR, NOON + timedelta(minutes=minute), failed=False, latency_ms=latency_ms)

    expected = {50: 2, 100: 1, 30_000: 1}
    [day] = rollups.performance(ORG, MONITOR, DAY, days=1)
    assert day.rollup == DailyRollup(day=DAY, checks=5, failures=0)
    assert day.response_times.counts == tuple(expected.get(bound, 0) for bound in BUCKET_BOUNDS_MS)
    assert table.scan()["Count"] == 1


def test_a_day_counted_before_response_times_has_none(rollups: RollupRepository) -> None:
    """An item with only check counters reads back with an empty histogram."""
    rollups.record(ORG, MONITOR, NOON, failed=False)

    [day] = rollups.performance(ORG, MONITOR, DAY, days=1)
    assert day.response_times == ResponseTimeHistogram()
